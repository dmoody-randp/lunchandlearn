import io
import json
import os
import sys
from decimal import Decimal

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest  # noqa: E402
from botocore.exceptions import ClientError  # noqa: E402

import collect_kpis  # noqa: E402

RED = {"model_key": "ergo", "bedrock_id": "us.amazon.ergo-1.0"}
BLUE = {"model_key": "opus-5-5", "bedrock_id": "us.anthropic.claude-opus-5-5"}


class FakeS3:
    def __init__(self, objects, errors=None, report_length=True):
        self.objects = objects
        self.errors = errors or {}  # key -> exception raised by get_object
        self.report_length = report_length
        self.reads = []

    def get_object(self, Bucket, Key):
        if Key in self.errors:
            raise self.errors[Key]
        if Key not in self.objects:
            raise client_error("NoSuchKey")
        data = self.objects[Key]
        body = io.BytesIO(data)
        original = body.read
        body.read = lambda n=-1: (self.reads.append(Key), original(n))[1]
        resp = {"Body": body}
        if self.report_length:
            resp["ContentLength"] = len(data)
        return resp


def client_error(code):
    return ClientError({"Error": {"Code": code, "Message": "x"}}, "GetObject")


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
    marker = "\n...[truncated]"
    assert out["results"]["red"]["final_answer"] == "a" * collect_kpis.ANSWER_LIMIT + marker
    assert len(out["results"]["red"]["final_answer"]) == 20 * 1024 + len(marker)
    assert out["results"]["red"]["kpis"]["check_output"] == "b" * collect_kpis.CHECK_OUTPUT_LIMIT + marker
    assert len(out["results"]["red"]["kpis"]["check_output"]) == 4 * 1024 + len(marker)


def load(objects, side="red", failed=False, **kw):
    return collect_kpis.load_result(FakeS3(objects, **kw), "bkt", "m-1", side, RED, failed)


# ---------------------------------------------------------------- size cap

def test_oversized_result_rejected_by_content_length_without_reading():
    data = b"{" + b" " * (collect_kpis.MAX_RESULT_BYTES + 10) + b"}"
    s3 = FakeS3({"matches/m-1/red/result.json": data})
    out = collect_kpis.load_result(s3, "bkt", "m-1", "red", RED, False)
    assert out["status"] == "error"
    assert out["error"] == "result.json too large (%d bytes, cap 262144)" % len(data)
    assert s3.reads == []  # rejected on ContentLength, body never read
    assert out["kpis"]["check_passed"] is False


def test_oversized_result_without_content_length_is_bounded_read():
    data = json.dumps({"status": "finished", "final_answer": "x" * (collect_kpis.MAX_RESULT_BYTES + 1)}).encode()
    s3 = FakeS3({"matches/m-1/red/result.json": data}, report_length=False)
    out = collect_kpis.load_result(s3, "bkt", "m-1", "red", RED, True)
    assert out["status"] == "error"
    assert out["error"] == "contestant task failed; result.json too large (cap 262144 bytes)"


def test_result_exactly_at_cap_is_accepted():
    base = {"status": "finished", "final_answer": "", "pad": ""}
    pad = collect_kpis.MAX_RESULT_BYTES - len(json.dumps(base).encode())
    base["pad"] = "p" * pad
    data = json.dumps(base).encode()
    assert len(data) == collect_kpis.MAX_RESULT_BYTES
    assert load({"matches/m-1/red/result.json": data})["status"] == "finished"


# ---------------------------------------------------------------- S3 error handling

@pytest.mark.parametrize("code", ["AccessDenied", "SlowDown", "InternalError", "ServiceUnavailable", "Throttling"])
def test_non_nosuchkey_s3_errors_are_reraised(code):
    err = client_error(code)
    s3 = FakeS3({}, errors={"matches/m-1/red/result.json": err})
    with pytest.raises(ClientError) as info:
        collect_kpis.load_result(s3, "bkt", "m-1", "red", RED, False)
    assert info.value is err
    with pytest.raises(ClientError):
        collect_kpis.collect({"match_id": "m-1", "red": RED, "blue": BLUE}, s3, FakeTable(), "bkt")


def test_non_client_error_is_reraised_and_match_not_updated():
    table = FakeTable()
    s3 = FakeS3({}, errors={"matches/m-1/blue/result.json": ConnectionError("reset")})
    with pytest.raises(ConnectionError):
        collect_kpis.collect({"match_id": "m-1", "red": RED, "blue": BLUE}, s3, table, "bkt")
    assert table.updates == []


def test_nosuchkey_synthesizes_with_clear_reason():
    out = load({})
    assert out["status"] == "error" and out["error"] == "result.json missing (NoSuchKey)"


@pytest.mark.parametrize("body,reason", [
    (b"{not json", "result.json unreadable (JSONDecodeError)"),
    (b"[1, 2]", "result.json unreadable (ValueError)"),
    (b'{"status": "\xff"}', "result.json unreadable (UnicodeDecodeError)"),
    (b"[" * 100000, "result.json unreadable (RecursionError)"),
])
def test_corrupt_or_wrong_shape_synthesized(body, reason):
    out = load({"matches/m-1/red/result.json": body})
    assert out["status"] == "error" and out["error"] == reason


# ---------------------------------------------------------------- sanitizing

def test_kpis_null_or_wrong_type_coerced_to_empty_dict():
    for bad in (None, [], "x", 5):
        raw = json.dumps({"status": "finished", "final_answer": "ok", "kpis": bad}).encode()
        out = load({"matches/m-1/red/result.json": raw})
        assert out["kpis"] == {}
        assert out["status"] == "finished"
    raw = json.dumps({"status": "finished", "final_answer": "ok"}).encode()  # key absent
    assert load({"matches/m-1/red/result.json": raw})["kpis"] == {}


def test_null_kpis_flow_through_collect_without_attribute_error():
    raw = json.dumps({"status": "finished", "final_answer": "ok", "kpis": None}).encode()
    s3 = FakeS3({"matches/m-1/red/result.json": raw, "matches/m-1/blue/result.json": good("blue", "opus-5-5")})
    out = collect_kpis.collect({"match_id": "m-1", "red": RED, "blue": BLUE}, s3, FakeTable(), "bkt")
    assert out["results"]["red"]["kpis"] == {}


def test_whitelist_drops_unknown_fields_and_wrong_types():
    raw = json.dumps({
        "status": "finished", "final_answer": "ok", "error": None, "side": "red", "model_key": "ergo",
        "evil": {"x": 1}, "__proto__": "y", "started_at": 5, "finished_at": "2026-01-01T00:00:00Z",
        "kpis": {"turns": 3, "tool_calls": True, "tool_errors": "2", "input_tokens": 10, "output_tokens": 7.5,
                 "cost_usd": 0.25, "wall_clock_s": 1.5, "files_changed": None, "check_passed": "yes",
                 "check_output": 12, "surprise": 1}}).encode()
    out = load({"matches/m-1/red/result.json": raw})
    assert out == {
        "match_id": "m-1", "side": "red", "model_key": "ergo", "bedrock_id": RED["bedrock_id"],
        "finished_at": "2026-01-01T00:00:00Z", "status": "finished", "final_answer": "ok", "error": None,
        "kpis": {"turns": 3, "input_tokens": 10, "output_tokens": 7.5, "cost_usd": 0.25, "wall_clock_s": 1.5},
    }


def test_nonfinite_numbers_dropped():
    raw = b'{"status": "finished", "kpis": {"turns": NaN, "cost_usd": Infinity, "tool_calls": 2}}'
    assert load({"matches/m-1/red/result.json": raw})["kpis"] == {"tool_calls": 2}


def test_status_and_error_strings_truncated_to_2000():
    raw = json.dumps({"status": "s" * 5000, "error": "e" * 5000, "final_answer": "ok"}).encode()
    out = load({"matches/m-1/red/result.json": raw})
    marker = "\n...[truncated]"
    assert out["status"] == "s" * 2000 + marker
    assert out["error"] == "e" * 2000 + marker


def test_missing_or_non_string_status_becomes_error():
    for raw in (b'{"final_answer": "x"}', b'{"status": {"a": 1}}', b'{"status": ""}'):
        assert load({"matches/m-1/red/result.json": raw})["status"] == "error"
