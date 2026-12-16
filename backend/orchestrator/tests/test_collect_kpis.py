import io
import json
import os
import sys
from decimal import Decimal

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from botocore.exceptions import ClientError  # noqa: E402

import collect_kpis  # noqa: E402

RED = {"model_key": "ergo", "bedrock_id": "us.amazon.ergo-1.0"}
BLUE = {"model_key": "opus-5-5", "bedrock_id": "us.anthropic.claude-opus-5-5"}


class FakeS3:
    def __init__(self, objects):
        self.objects = objects

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey", "Message": "nope"}}, "GetObject")
        return {"Body": io.BytesIO(self.objects[Key])}


class FakeTable:
    def __init__(self):
        self.updates = []

    def update_item(self, **kw):
        self.updates.append(kw)


def good(side, model):
    return json.dumps({"match_id": "m-1", "side": side, "model_key": model, "status": "finished",
                       "final_answer": "ok", "kpis": {"turns": 3, "cost_usd": 0.25, "check_passed": True}}).encode()


def test_both_results_present():
    s3 = FakeS3({"matches/m-1/red/result.json": good("red", "ergo"),
                 "matches/m-1/blue/result.json": good("blue", "opus-5-5")})
    table = FakeTable()
    event = {"match_id": "m-1", "red": RED, "blue": BLUE,
             "contestants": [{"side": "red", "failed": False}, {"side": "blue", "failed": False}]}
    out = collect_kpis.collect(event, s3, table, "bkt")
    assert out["results"]["red"]["status"] == "finished"
    assert out["results"]["blue"]["kpis"]["turns"] == 3
    upd = table.updates[0]
    assert upd["Key"] == {"match_id": "m-1"}
    assert upd["ExpressionAttributeValues"][":s"] == "judging"
    stored = upd["ExpressionAttributeValues"][":r"]
    assert stored["red"]["kpis"]["cost_usd"] == Decimal("0.25")  # floats converted for DynamoDB


def test_missing_result_json_is_synthesized_as_error():
    s3 = FakeS3({"matches/m-1/blue/result.json": good("blue", "opus-5-5")})
    table = FakeTable()
    event = {"match_id": "m-1", "red": RED, "blue": BLUE,
             "contestants": [{"side": "red", "failed": True}, {"side": "blue", "failed": False}]}
    out = collect_kpis.collect(event, s3, table, "bkt")
    red = out["results"]["red"]
    assert red["status"] == "error"
    assert red["side"] == "red" and red["match_id"] == "m-1"
    assert red["model_key"] == "ergo" and red["bedrock_id"] == RED["bedrock_id"]
    assert "result.json missing" in red["error"] and "contestant task failed" in red["error"]
    assert red["final_answer"] == ""
    assert red["kpis"]["check_passed"] is False and red["kpis"]["turns"] == 0
    assert out["results"]["blue"]["status"] == "finished"
    assert table.updates[0]["ExpressionAttributeValues"][":s"] == "judging"


def test_both_missing_still_completes_and_corrupt_json_synthesized():
    s3 = FakeS3({"matches/m-1/blue/result.json": b"{not json"})
    out = collect_kpis.collect({"match_id": "m-1", "red": RED, "blue": BLUE}, s3, FakeTable(), "bkt")
    assert out["results"]["red"]["status"] == "error"
    assert out["results"]["blue"]["status"] == "error"


def test_long_final_answer_truncated():
    big = json.dumps({"status": "finished", "final_answer": "a" * 100000, "kpis": {"check_output": "b" * 9000}}).encode()
    s3 = FakeS3({"matches/m-1/red/result.json": big})
    out = collect_kpis.collect({"match_id": "m-1", "red": RED, "blue": BLUE}, s3, FakeTable(), "bkt")
    assert len(out["results"]["red"]["final_answer"]) < 21000
    assert len(out["results"]["red"]["kpis"]["check_output"]) < 4200
