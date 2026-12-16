"""Finalize (llm-arena-finalize): write the terminal match state (complete or failed).

Success input:  {"match_id", "verdict", "elo_delta"}
Failure input:  the workflow state plus {"error": {"Error": ..., "Cause": ...}} (from a Catch).
"""
import json

from orch_util import log, matches_table, now_iso, to_dynamo

ERROR_LIMIT = 2000


def format_error(error):
    if isinstance(error, dict):
        name = error.get("Error") or "Error"
        cause = error.get("Cause") or ""
        if isinstance(cause, str):
            try:  # Lambda failures embed a JSON cause with errorMessage
                parsed = json.loads(cause)
                if isinstance(parsed, dict) and parsed.get("errorMessage"):
                    cause = parsed["errorMessage"]
            except ValueError:
                pass
        text = "%s: %s" % (name, cause) if cause else str(name)
    else:
        text = str(error)
    return text[:ERROR_LIMIT]


def finalize(event, matches):
    match_id = event["match_id"]
    now = now_iso()
    if event.get("error"):
        err = format_error(event["error"])
        matches.update_item(
            Key={"match_id": match_id},
            UpdateExpression="SET #s = :s, #e = :e, completed_at = :c",
            ExpressionAttributeNames={"#s": "status", "#e": "error"},
            ExpressionAttributeValues={":s": "failed", ":e": err, ":c": now})
        log(event="finalized_failed", match_id=match_id, error=err)
        return {"match_id": match_id, "status": "failed", "error": err}

    values = {":s": "complete", ":v": to_dynamo(event["verdict"]),
              ":d": to_dynamo(event.get("elo_delta") or {}), ":c": now, ":n": None}
    matches.update_item(
        Key={"match_id": match_id},
        UpdateExpression="SET #s = :s, verdict = :v, elo_delta = :d, completed_at = :c, #e = :n",
        ExpressionAttributeNames={"#s": "status", "#e": "error"},
        ExpressionAttributeValues=values)
    log(event="finalized_complete", match_id=match_id, winner=event["verdict"].get("winner"))
    return {"match_id": match_id, "status": "complete"}


def handler(event, context=None):
    return finalize(event, matches_table())
