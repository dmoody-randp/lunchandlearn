"""UpdateElo (llm-arena-update-elo): atomically update both ratings and record elo_delta.

Ratings and the match's elo_delta are written in one DynamoDB transaction. Each rating
write is conditional on the row not having changed (matches counter) and the match write
is conditional on elo_delta not yet existing, which makes Step Functions retries
idempotent. On a conflict we re-read and retry.
"""
import random
import time

from botocore.exceptions import ClientError

import elo
from orch_util import env, log, now_iso

MAX_ATTEMPTS = 8
RETRYABLE = {"TransactionCanceledException", "TransactionConflictException",
             "ConditionalCheckFailedException", "ProvisionedThroughputExceededException"}


def _n(value):
    return {"N": format(value, "f") if isinstance(value, float) else str(value)}


def _parse_rating(item, model_key):
    if not item:
        return {"model_key": model_key, "elo": elo.INITIAL_ELO, "wins": 0, "losses": 0,
                "draws": 0, "matches": 0, "exists": False}
    return {"model_key": model_key, "exists": True,
            "elo": float(item["elo"]["N"]), "wins": int(item.get("wins", {"N": "0"})["N"]),
            "losses": int(item.get("losses", {"N": "0"})["N"]),
            "draws": int(item.get("draws", {"N": "0"})["N"]),
            "matches": int(item.get("matches", {"N": "0"})["N"])}


def _existing_delta(item):
    m = (item or {}).get("elo_delta", {}).get("M")
    if not m:
        return None
    return {"red": float(m["red"]["N"]), "blue": float(m["blue"]["N"])}


def _rating_put(table, rating, outcome, new_elo, now):
    wins = rating["wins"] + (1 if outcome == "win" else 0)
    losses = rating["losses"] + (1 if outcome == "loss" else 0)
    draws = rating["draws"] + (1 if outcome == "draw" else 0)
    put = {
        "TableName": table,
        "Item": {"model_key": {"S": rating["model_key"]}, "elo": _n(round(new_elo, 4)),
                 "wins": _n(wins), "losses": _n(losses), "draws": _n(draws),
                 "matches": _n(rating["matches"] + 1), "updated_at": {"S": now}},
    }
    if rating["exists"]:
        put["ConditionExpression"] = "matches = :m"
        put["ExpressionAttributeValues"] = {":m": _n(rating["matches"])}
    else:
        put["ConditionExpression"] = "attribute_not_exists(model_key)"
    return {"Put": put}


def _outcome(winner, side):
    if winner == "draw":
        return "draw"
    return "win" if winner == side else "loss"


def apply_elo(match_id, red_key, blue_key, winner, ddb, ratings_table, matches_table,
              sleep=time.sleep):
    if winner not in ("red", "blue", "draw"):
        raise ValueError("invalid winner: %r" % (winner,))
    if red_key == blue_key:
        raise ValueError("red and blue must be different models")

    last = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        match_item = ddb.get_item(TableName=matches_table, Key={"match_id": {"S": match_id}},
                                  ConsistentRead=True).get("Item")
        done = _existing_delta(match_item)
        if done:
            log(event="elo_already_applied", match_id=match_id)
            return done

        red = _parse_rating(ddb.get_item(TableName=ratings_table, Key={"model_key": {"S": red_key}},
                                         ConsistentRead=True).get("Item"), red_key)
        blue = _parse_rating(ddb.get_item(TableName=ratings_table, Key={"model_key": {"S": blue_key}},
                                          ConsistentRead=True).get("Item"), blue_key)
        new_red, new_blue, d_red, d_blue = elo.update_ratings(red["elo"], blue["elo"], winner)
        delta = {"red": round(d_red, 2), "blue": round(d_blue, 2)}
        now = now_iso()
        try:
            ddb.transact_write_items(TransactItems=[
                _rating_put(ratings_table, red, _outcome(winner, "red"), new_red, now),
                _rating_put(ratings_table, blue, _outcome(winner, "blue"), new_blue, now),
                {"Update": {
                    "TableName": matches_table, "Key": {"match_id": {"S": match_id}},
                    "UpdateExpression": "SET elo_delta = :d",
                    "ConditionExpression": "attribute_exists(match_id) AND attribute_not_exists(elo_delta)",
                    "ExpressionAttributeValues": {":d": {"M": {"red": _n(delta["red"]),
                                                              "blue": _n(delta["blue"])}}}}},
            ])
            log(event="elo_updated", match_id=match_id, winner=winner, delta=delta, attempt=attempt)
            return delta
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code not in RETRYABLE:
                raise
            last = exc
            log(event="elo_conflict_retry", match_id=match_id, attempt=attempt, code=code)
            sleep(random.uniform(0.05, 0.25) * attempt)
    raise RuntimeError("could not update ratings after %d attempts: %s" % (MAX_ATTEMPTS, last))


def handler(event, context=None):
    import boto3
    verdict = event["verdict"]
    delta = apply_elo(event["match_id"], event["red_model_key"], event["blue_model_key"],
                      verdict["winner"], boto3.client("dynamodb"),
                      env("RATINGS_TABLE", "llm-arena-ratings"),
                      env("MATCHES_TABLE", "llm-arena-matches"))
    return {"match_id": event["match_id"], "verdict": verdict, "elo_delta": delta}
