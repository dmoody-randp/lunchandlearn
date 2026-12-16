"""CollectKpis (llm-arena-collect-kpis): gather both result.json files, store them, status=judging."""
import json
import math

from orch_util import env, log, matches_table, now_iso, to_dynamo

SIDES = ("red", "blue")
MAX_RESULT_BYTES = 256 * 1024
ANSWER_LIMIT = 20 * 1024
CHECK_OUTPUT_LIMIT = 4 * 1024
ERROR_LIMIT = 2000
STATUS_LIMIT = 2000
FIELD_LIMIT = 200

# Whitelist of contestant-written result.json fields (SPEC section 5); everything else is dropped.
ID_FIELDS = ("match_id", "side", "model_key", "bedrock_id", "started_at", "finished_at")
INT_KPIS = ("turns", "tool_calls", "tool_errors", "input_tokens", "output_tokens", "files_changed")
FLOAT_KPIS = ("cost_usd", "wall_clock_s")


def synthesize_error_result(match_id, side, contestant, reason, now=None):
    """A status:"error" ContestantResult for a contestant that never wrote a usable result.json."""
    now = now or now_iso()
    return {
        "match_id": match_id, "side": side,
        "model_key": contestant.get("model_key"), "bedrock_id": contestant.get("bedrock_id"),
        "status": "error", "final_answer": "", "error": reason[:ERROR_LIMIT],
        "kpis": {"turns": 0, "tool_calls": 0, "tool_errors": 0, "input_tokens": 0,
                 "output_tokens": 0, "cost_usd": 0.0, "wall_clock_s": 0.0,
                 "check_passed": False, "check_output": "", "files_changed": 0},
        "started_at": now, "finished_at": now,
    }


def _truncate(text, limit):
    return text if len(text) <= limit else text[:limit] + "\n...[truncated]"


def _error_code(exc):
    response = getattr(exc, "response", None)
    return (response or {}).get("Error", {}).get("Code") if isinstance(response, dict) else None


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def sanitize_result(raw, match_id, side, contestant):
    """Whitelist fields and types of a contestant-written result; truncate free text."""
    result = {}
    for name in ID_FIELDS:
        value = raw.get(name)
        if isinstance(value, str):
            result[name] = value[:FIELD_LIMIT]
    result["match_id"] = result.get("match_id") or match_id
    result["side"] = result.get("side") or side
    result["model_key"] = result.get("model_key") or contestant.get("model_key")
    result["bedrock_id"] = result.get("bedrock_id") or contestant.get("bedrock_id")

    status = raw.get("status")
    result["status"] = _truncate(status, STATUS_LIMIT) if isinstance(status, str) and status else "error"
    answer = raw.get("final_answer")
    result["final_answer"] = _truncate(answer, ANSWER_LIMIT) if isinstance(answer, str) else ""
    error = raw.get("error")
    result["error"] = _truncate(error, ERROR_LIMIT) if isinstance(error, str) and error else None

    raw_kpis = raw.get("kpis")
    raw_kpis = raw_kpis if isinstance(raw_kpis, dict) else {}
    kpis = {}
    for name in INT_KPIS + FLOAT_KPIS:
        if _is_number(raw_kpis.get(name)):
            kpis[name] = raw_kpis[name]
    if isinstance(raw_kpis.get("check_passed"), bool):
        kpis["check_passed"] = raw_kpis["check_passed"]
    if isinstance(raw_kpis.get("check_output"), str):
        kpis["check_output"] = _truncate(raw_kpis["check_output"], CHECK_OUTPUT_LIMIT)
    result["kpis"] = kpis
    return result


def load_result(s3, bucket, match_id, side, contestant, failed):
    """Load one side's result.json.

    Only a missing object, an oversized object, or content that is not a JSON object yields a
    synthesized status:"error" result. Every other S3 error (throttling, 5xx, AccessDenied) is
    re-raised so the state machine's Retry/Catch handles it.
    """
    key = "matches/%s/%s/result.json" % (match_id, side)
    reason = None
    try:
        resp = s3.get_object(Bucket=bucket, Key=key)
    except Exception as exc:  # noqa: BLE001 - narrowed below; everything but NoSuchKey is re-raised
        if _error_code(exc) != "NoSuchKey":
            raise
        reason = "result.json missing (NoSuchKey)"
        resp = None

    raw = None
    if resp is not None:
        length = resp.get("ContentLength")
        if isinstance(length, int) and length > MAX_RESULT_BYTES:
            reason = "result.json too large (%d bytes, cap %d)" % (length, MAX_RESULT_BYTES)
        else:
            body = resp["Body"].read(MAX_RESULT_BYTES + 1)
            if len(body) > MAX_RESULT_BYTES:
                reason = "result.json too large (cap %d bytes)" % MAX_RESULT_BYTES
            else:
                try:
                    raw = json.loads(body)
                    if not isinstance(raw, dict):
                        raise ValueError("result.json is not an object")
                except (ValueError, RecursionError) as exc:  # JSONDecodeError/UnicodeDecodeError are ValueErrors
                    reason = "result.json unreadable (%s)" % type(exc).__name__
                    raw = None

    if raw is None:
        if failed:
            reason = "contestant task failed; " + reason
        log(event="result_synthesized", match_id=match_id, side=side, reason=reason)
        return synthesize_error_result(match_id, side, contestant, reason)
    return sanitize_result(raw, match_id, side, contestant)


def collect(event, s3, matches, bucket):
    match_id = event["match_id"]
    branch_failed = {}
    for item in event.get("contestants") or []:
        if isinstance(item, dict) and item.get("side"):
            branch_failed[item["side"]] = bool(item.get("failed"))
    results = {
        side: load_result(s3, bucket, match_id, side, event.get(side) or {}, branch_failed.get(side, False))
        for side in SIDES
    }
    matches.update_item(
        Key={"match_id": match_id},
        UpdateExpression="SET results = :r, #s = :s",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":r": to_dynamo(results), ":s": "judging"},
    )
    log(event="collected", match_id=match_id,
        statuses={s: results[s].get("status") for s in SIDES})
    return {"match_id": match_id, "results": results}


def handler(event, context=None):
    import boto3
    return collect(event, boto3.client("s3"), matches_table(), env("ARTIFACTS_BUCKET"))
