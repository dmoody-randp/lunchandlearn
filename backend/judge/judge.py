"""Judge Lambda (llm-arena-judge): blinded, position-randomized LLM judging (SPEC section 7).

Event:  {"match_id", "task": {...}, "results": {"red": ContestantResult, "blue": ...},
         "judge": {"model_key": "opus-5-5", "mode": "single|both_orders"}}
Returns the Verdict dict and writes it to s3://<artifacts>/matches/<match_id>/verdict.json.
"""
import json
import logging
import os
import time

import blinding
import kpi_score as kpi
from models import DEFAULT_JUDGE, bedrock_id

LOG = logging.getLogger()
LOG.setLevel(logging.INFO)

SIDES = ("red", "blue")
DIFF_LIMIT = 12 * 1024
ANSWER_LIMIT = 12 * 1024
CHECK_OUTPUT_LIMIT = 2 * 1024
RAW_LIMIT = 6 * 1024
DRAW_MARGIN = 1.0           # |total diff| < 1.0 -> draw
DISAGREE_MARGIN = 2.0       # both_orders: split winners and totals within 2 points -> draw

SYSTEM_PROMPT = (
    "You are an impartial judge of two anonymous AI contestants, Contestant X and "
    "Contestant Y, who attempted the same task. Judge only the quality of their work "
    "against the task and rubric. Reply with a single JSON object and nothing else."
)

JSON_FORMAT = (
    'Reply with STRICT JSON only, in exactly this shape (scores are numbers 0-100):\n'
    '{"X":{"score":0,"strengths":"...","weaknesses":"..."},'
    '"Y":{"score":0,"strengths":"...","weaknesses":"..."},'
    '"winner":"X|Y|draw","rationale":"..."}'
)

RETRY_SUFFIX = (
    "\n\nYour previous reply could not be parsed. Reply again with ONLY the JSON object "
    "described above - no prose, no markdown fences."
)


def log(**kw):
    LOG.info(json.dumps(kw, default=str))


def _truncate(text, limit):
    text = text if isinstance(text, str) else ("" if text is None else str(text))
    raw = text.encode("utf-8", "replace")
    if len(raw) <= limit:
        return text
    return raw[:limit].decode("utf-8", "ignore") + "\n...[truncated]"


# --------------------------------------------------------------------------- parsing

def _extract_json_objects(text):
    """Yield every top-level JSON object decodable from `text`, in order."""
    decoder = json.JSONDecoder()
    idx = 0
    while True:
        start = text.find("{", idx)
        if start < 0:
            return
        try:
            obj, end = decoder.raw_decode(text, start)
        except ValueError:
            idx = start + 1
            continue
        if isinstance(obj, dict):
            yield obj
        idx = end


def _clamp_score(value):
    if isinstance(value, bool):
        raise ValueError("score must be numeric")
    if isinstance(value, str):
        value = float(value.strip())
    if not isinstance(value, (int, float)):
        raise ValueError("score must be numeric")
    return max(0.0, min(100.0, float(value)))


def parse_judgement(text):
    """Parse a judge reply into {"X":{...},"Y":{...},"winner","rationale"}; raise ValueError."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("empty judge reply")
    last_err = ValueError("no JSON object found")
    for obj in _extract_json_objects(text):
        try:
            out = {}
            for label in ("X", "Y"):
                entry = obj[label]
                if not isinstance(entry, dict):
                    raise ValueError("%s must be an object" % label)
                out[label] = {
                    "score": _clamp_score(entry["score"]),
                    "strengths": str(entry.get("strengths", "")),
                    "weaknesses": str(entry.get("weaknesses", "")),
                }
            winner = str(obj.get("winner", "")).strip()
            low = winner.lower()
            if winner.upper() in ("X", "Y"):
                winner = winner.upper()
            elif low in ("draw", "tie"):
                winner = "draw"
            else:
                if out["X"]["score"] > out["Y"]["score"]:
                    winner = "X"
                elif out["Y"]["score"] > out["X"]["score"]:
                    winner = "Y"
                else:
                    winner = "draw"
            out["winner"] = winner
            out["rationale"] = str(obj.get("rationale", ""))
            return out
        except (KeyError, ValueError, TypeError) as exc:
            last_err = ValueError("invalid judge JSON: %s" % exc)
    raise last_err


# --------------------------------------------------------------------------- prompt

def _fmt_num(value, digits=1):
    try:
        return ("%." + str(digits) + "f") % float(value)
    except (TypeError, ValueError):
        return "n/a"


def _contestant_block(label, result, diff, has_check):
    kp = (result or {}).get("kpis") or {}
    tokens = (kpi.metric(result, "tokens"))
    lines = ["=== Contestant %s ===" % label,
             "Run status: %s" % ((result or {}).get("status") or "unknown")]
    if has_check:
        passed = kp.get("check_passed")
        lines.append("Automated check: %s" % ("PASSED" if passed is True else "FAILED"))
        if kp.get("check_output"):
            lines.append("Check output:\n" + _truncate(kp.get("check_output"), CHECK_OUTPUT_LIMIT))
    else:
        lines.append("Automated check: none for this task")
    lines.append("KPIs: turns=%s, tool_calls=%s, tool_errors=%s, tokens=%d, wall_clock_s=%s, files_changed=%s" % (
        kp.get("turns", "n/a"), kp.get("tool_calls", "n/a"), kp.get("tool_errors", "n/a"),
        int(tokens), _fmt_num(kp.get("wall_clock_s")), kp.get("files_changed", "n/a")))
    if (result or {}).get("error"):
        lines.append("Error: %s" % _truncate(result["error"], 1024))
    lines.append("Final answer:\n" + (_truncate((result or {}).get("final_answer") or "(none)", ANSWER_LIMIT)))
    lines.append("Workspace diff:\n" + (_truncate(diff, DIFF_LIMIT) if diff else "(no changes recorded)"))
    return "\n".join(lines)


def build_prompt(task, mapping, results, diffs):
    """Build the blinded user prompt. `mapping` maps X/Y -> red/blue. Output is fully scrubbed."""
    has_check = bool(task.get("check_command"))
    parts = [
        "TASK GIVEN TO BOTH CONTESTANTS:\n" + _truncate(task.get("prompt") or "", ANSWER_LIMIT),
        "RUBRIC / GUIDANCE:\n" + (_truncate(task.get("rubric"), ANSWER_LIMIT) if task.get("rubric")
                                  else "(none - use general judgement of correctness and quality)"),
    ]
    for label in ("X", "Y"):
        side = mapping[label]
        parts.append(_contestant_block(label, results.get(side), diffs.get(side, ""), has_check))
    parts.append(JSON_FORMAT)
    return blinding.scrub("\n\n".join(parts))


# --------------------------------------------------------------------------- bedrock

def converse_text(bedrock, model_id, prompt):
    resp = bedrock.converse(
        modelId=model_id,
        system=[{"text": SYSTEM_PROMPT}],
        messages=[{"role": "user", "content": [{"text": prompt}]}],
        inferenceConfig={"maxTokens": 4096},
    )
    blocks = (((resp or {}).get("output") or {}).get("message") or {}).get("content") or []
    return "".join(b.get("text", "") for b in blocks if isinstance(b, dict))


def judge_once(bedrock, model_id, prompt):
    """One judging call with a single retry on parse/API failure.

    Returns {"parsed": dict|None, "fallback": bool, "attempts": int, "raw": [str], "errors": [str]}.
    """
    raws, errors = [], []
    for attempt in (1, 2):
        text = prompt if attempt == 1 else prompt + RETRY_SUFFIX
        try:
            raw = converse_text(bedrock, model_id, text)
            raws.append(_truncate(raw, RAW_LIMIT))
            return {"parsed": parse_judgement(raw), "fallback": False,
                    "attempts": attempt, "raw": raws, "errors": errors}
        except Exception as exc:  # noqa: BLE001 - API errors and parse errors both retried
            errors.append("%s: %s" % (type(exc).__name__, str(exc)[:300]))
            log(event="judge_attempt_failed", attempt=attempt, error=errors[-1])
            if attempt == 1 and not isinstance(exc, ValueError):
                time.sleep(float(os.environ.get("JUDGE_RETRY_DELAY_S", "1")))
    fallback = {"X": {"score": 50.0, "strengths": "", "weaknesses": ""},
                "Y": {"score": 50.0, "strengths": "", "weaknesses": ""},
                "winner": "draw",
                "rationale": "Judge output could not be parsed after one retry (%s); "
                             "rubric scores fell back to 50/50." % "; ".join(errors)}
    return {"parsed": fallback, "fallback": True, "attempts": 2, "raw": raws, "errors": errors}


# --------------------------------------------------------------------------- decision

def decide(total, call_winners=None):
    """Return the final winner from totals (and, for both_orders, per-call winners)."""
    diff = total["red"] - total["blue"]
    if call_winners and len(call_winners) > 1 and len(set(call_winners)) > 1 \
            and abs(diff) <= DISAGREE_MARGIN:
        return "draw"
    if abs(diff) < DRAW_MARGIN:
        return "draw"
    return "red" if diff > 0 else "blue"


def run_judging(task, results, judge_cfg, diffs, bedrock, chooser=None):
    """Pure judging pipeline (no S3). Returns the Verdict dict."""
    judge_key = (judge_cfg or {}).get("model_key") or DEFAULT_JUDGE
    mode = (judge_cfg or {}).get("mode") or "single"
    if mode not in ("single", "both_orders"):
        raise ValueError("invalid judge mode: %r" % (mode,))
    model_id = bedrock_id(judge_key)
    has_check = bool(task.get("check_command"))

    mapping = blinding.make_mapping(chooser)
    mappings = [mapping] if mode == "single" else [mapping, blinding.swap_mapping(mapping)]

    calls = []
    for m in mappings:
        prompt = build_prompt(task, m, results, diffs)
        out = judge_once(bedrock, model_id, prompt)
        parsed = out["parsed"]
        by_side = {m[label]: parsed[label]["score"] for label in ("X", "Y")}
        winner_label = parsed["winner"]
        calls.append({
            "mapping": m, "by_side": by_side, "fallback": out["fallback"],
            "winner_side": "draw" if winner_label == "draw" else m[winner_label],
            "parsed": parsed, "out": out,
        })

    rubric = {s: round(sum(c["by_side"][s] for c in calls) / len(calls), 2) for s in SIDES}
    kpis = kpi.kpi_score(results, has_check)
    total = {s: round(0.5 * kpis[s] + 0.5 * rubric[s], 2) for s in SIDES}
    winner = decide(total, [c["winner_side"] for c in calls])

    rationale_parts = []
    for i, c in enumerate(calls, 1):
        m = c["mapping"]
        head = "Judge call %d (X=%s, Y=%s)" % (i, m["X"], m["Y"]) if len(calls) > 1 else "Judge"
        rationale_parts.append("%s: %s" % (head, c["parsed"]["rationale"].strip()))
    summary = "De-blinded: X=%s, Y=%s. KPI %s/%s, rubric %s/%s, total %s/%s (red/blue) -> %s." % (
        mapping["X"], mapping["Y"], kpis["red"], kpis["blue"], rubric["red"], rubric["blue"],
        total["red"], total["blue"], winner)
    if len(calls) > 1 and len({c["winner_side"] for c in calls}) > 1:
        summary += " The two judge orderings disagreed on the winner."
    rationale_parts.append(summary)

    return {
        "winner": winner,
        "judge_model_key": judge_key,
        "mode": mode,
        "blinding": mapping,
        "kpi_score": kpis,
        "rubric_score": rubric,
        "total": total,
        "rationale": "\n\n".join(rationale_parts),
        "raw_judgements": [{
            "mapping": c["mapping"], "winner_side": c["winner_side"], "fallback": c["fallback"],
            "attempts": c["out"]["attempts"], "errors": c["out"]["errors"],
            "parsed": c["parsed"], "raw": c["out"]["raw"],
        } for c in calls],
    }


# --------------------------------------------------------------------------- lambda

def read_diff(s3, bucket, match_id, side):
    key = "matches/%s/%s/workspace.diff" % (match_id, side)
    try:
        body = s3.get_object(Bucket=bucket, Key=key)["Body"].read(DIFF_LIMIT + 1)
    except Exception as exc:  # noqa: BLE001 - missing diff is normal for crashed contestants
        log(event="diff_unavailable", key=key, error=type(exc).__name__)
        return ""
    return _truncate(body.decode("utf-8", "replace"), DIFF_LIMIT)


def run_judge(event, s3, bedrock, bucket, chooser=None):
    match_id = event["match_id"]
    task = event.get("task") or {}
    results = event["results"]
    diffs = {s: read_diff(s3, bucket, match_id, s) for s in SIDES}
    verdict = run_judging(task, results, event.get("judge"), diffs, bedrock, chooser)
    s3.put_object(Bucket=bucket, Key="matches/%s/verdict.json" % match_id,
                  Body=json.dumps(verdict).encode("utf-8"), ContentType="application/json")
    log(event="judged", match_id=match_id, winner=verdict["winner"], mode=verdict["mode"])
    return verdict


def handler(event, context=None):
    import boto3
    from botocore.config import Config

    bucket = os.environ["ARTIFACTS_BUCKET"]
    s3 = boto3.client("s3")
    bedrock = boto3.client("bedrock-runtime", config=Config(
        read_timeout=240, connect_timeout=10, retries={"max_attempts": 3, "mode": "standard"}))
    return run_judge(event, s3, bedrock, bucket)
