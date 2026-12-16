"""CollectKpis (llm-arena-collect-kpis): gather both result.json files, store them, status=judging."""
import json

from orch_util import env, log, matches_table, now_iso, to_dynamo

SIDES = ("red", "blue")
ANSWER_LIMIT = 20 * 1024
CHECK_OUTPUT_LIMIT = 4 * 1024
ERROR_LIMIT = 1024


def synthesize_error_result(match_id, side, contestant, reason, now=None):
    """A status:"error" ContestantResult for a contestant that never wrote result.json."""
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


def load_result(s3, bucket, match_id, side, contestant, failed):
    key = "matches/%s/%s/result.json" % (match_id, side)
    try:
        body = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
        result = json.loads(body)
        if not isinstance(result, dict):
            raise ValueError("result.json is not an object")
    except Exception as exc:  # noqa: BLE001 - missing/corrupt result -> synthesized error result
        code = getattr(exc, "response", {}).get("Error", {}).get("Code")
        reason = "result.json missing or unreadable (%s)" % (code or type(exc).__name__)
        if failed:
            reason = "contestant task failed; " + reason
        log(event="result_synthesized", match_id=match_id, side=side, reason=reason)
        return synthesize_error_result(match_id, side, contestant, reason)

    result.setdefault("match_id", match_id)
    result.setdefault("side", side)
    result.setdefault("model_key", contestant.get("model_key"))
    result.setdefault("bedrock_id", contestant.get("bedrock_id"))
    result["final_answer"] = _truncate(str(result.get("final_answer") or ""), ANSWER_LIMIT)
    kpis = result.setdefault("kpis", {})
    if isinstance(kpis.get("check_output"), str):
        kpis["check_output"] = _truncate(kpis["check_output"], CHECK_OUTPUT_LIMIT)
    return result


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
