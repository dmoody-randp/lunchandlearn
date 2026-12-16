import json
import os
import sys
from decimal import Decimal

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest  # noqa: E402

import finalize  # noqa: E402
import prepare_match  # noqa: E402


class FakeTable:
    def __init__(self, items=None):
        self.items = items or {}
        self.updates = []

    def get_item(self, Key):
        k = list(Key.values())[0]
        return {"Item": self.items[k]} if k in self.items else {}

    def update_item(self, **kw):
        self.updates.append(kw)


class FakeSsm:
    def __init__(self, subnets="subnet-a,subnet-b", sg="sg-1"):
        self.values = {"/llm-arena/subnet_ids": subnets, "/llm-arena/contestant_sg_id": sg}
        self.calls = 0

    def get_parameter(self, Name):
        self.calls += 1
        return {"Parameter": {"Value": self.values[Name]}}


def test_finalize_complete():
    t = FakeTable()
    out = finalize.finalize({"match_id": "m-1", "verdict": {"winner": "red", "total": {"red": 70.5, "blue": 60.0}},
                             "elo_delta": {"red": 16.0, "blue": -16.0}}, t)
    assert out["status"] == "complete"
    u = t.updates[0]
    assert u["ExpressionAttributeValues"][":s"] == "complete"
    assert u["ExpressionAttributeValues"][":v"]["total"]["red"] == Decimal("70.5")
    assert u["ExpressionAttributeValues"][":d"]["blue"] == Decimal("-16.0")
    assert u["ExpressionAttributeValues"][":n"] is None  # clears error
    assert "completed_at" in u["UpdateExpression"]


def test_finalize_failed_formats_step_functions_error():
    t = FakeTable()
    cause = json.dumps({"errorMessage": "judge exploded", "errorType": "ValueError"})
    out = finalize.finalize({"match_id": "m-1", "task": {"big": "state"},
                             "error": {"Error": "ValueError", "Cause": cause}}, t)
    assert out["status"] == "failed"
    u = t.updates[0]
    assert u["ExpressionAttributeValues"][":s"] == "failed"
    assert u["ExpressionAttributeValues"][":e"] == "ValueError: judge exploded"
    assert ":v" not in u["ExpressionAttributeValues"]


def test_finalize_failed_truncates_and_handles_plain_error():
    assert len(finalize.format_error({"Error": "X", "Cause": "c" * 10000})) == finalize.ERROR_LIMIT
    assert finalize.format_error("boom") == "boom"


def test_prepare_match_returns_config_and_marks_running():
    matches = FakeTable({"m-1": {"match_id": "m-1", "task_id": "t-1", "red": {"model_key": "ergo"},
                                 "blue": {"model_key": "nova-pro"}, "judge": {"model_key": "sonnet-5-5", "mode": "both_orders"}}})
    tasks = FakeTable({"t-1": {"task_id": "t-1", "name": "n", "prompt": "p",
                               "limits": {"max_turns": Decimal(40), "timeout_s": Decimal(900)}}})
    out = prepare_match.prepare("m-1", "arn:sfn:exec", matches, tasks, FakeSsm())
    assert out["red"] == {"model_key": "ergo", "bedrock_id": "us.amazon.ergo-1.0"}
    assert out["blue"]["bedrock_id"] == "us.amazon.nova-pro-v1:0"
    assert out["judge"] == {"model_key": "sonnet-5-5", "mode": "both_orders"}
    assert out["subnets"] == ["subnet-a", "subnet-b"] and out["sg"] == "sg-1"
    assert out["task"]["limits"] == {"max_turns": 40, "timeout_s": 900}
    json.dumps(out)  # Decimal-free, Step Functions safe
    u = matches.updates[0]
    assert u["ExpressionAttributeValues"][":s"] == "running"
    assert u["ExpressionAttributeValues"][":a"] == "arn:sfn:exec"


def test_prepare_match_defaults_judge_and_rejects_missing():
    matches = FakeTable({"m-1": {"match_id": "m-1", "task_id": "t-1", "red": {"model_key": "ergo"}, "blue": {"model_key": "haiku-5-5"}}})
    tasks = FakeTable({"t-1": {"task_id": "t-1"}})
    out = prepare_match.prepare("m-1", None, matches, tasks, FakeSsm())
    assert out["judge"] == {"model_key": "opus-5-5", "mode": "single"}
    assert ":a" not in matches.updates[0]["ExpressionAttributeValues"]
    with pytest.raises(ValueError):
        prepare_match.prepare("m-404", None, matches, tasks, FakeSsm())
    with pytest.raises(ValueError):
        prepare_match.prepare("m-1", None, matches, FakeTable(), FakeSsm())
    with pytest.raises(ValueError):
        prepare_match.prepare("m-1", None, matches, tasks, FakeSsm(subnets="", sg="sg-1"))


def _match(red="ergo", blue="nova-pro", judge=None):
    item = {"match_id": "m-1", "task_id": "t-1", "red": {"model_key": red}, "blue": {"model_key": blue}}
    if judge is not None:
        item["judge"] = judge
    return FakeTable({"m-1": item}), FakeTable({"t-1": {"task_id": "t-1"}})


@pytest.mark.parametrize("red,blue,judge,needle", [
    ("gpt-9", "nova-pro", None, "unknown model_key: 'gpt-9'"),
    ("ergo", "nope", None, "unknown model_key: 'nope'"),
    ("ergo", "nova-pro", {"model_key": "gemini"}, "unknown model_key: 'gemini'"),
    ("ergo", "nova-pro", {"model_key": "opus-5-5", "mode": "triple"}, "invalid judge mode: 'triple'"),
    (["ergo"], "nova-pro", None, "invalid red model_key"),
    ("ergo", "nova-pro", {"model_key": 7}, "invalid judge model_key"),
])
def test_prepare_match_rejects_bad_config_before_marking_running(red, blue, judge, needle):
    matches, tasks = _match(red, blue, judge)
    ssm = FakeSsm()
    with pytest.raises(ValueError, match=needle.replace("[", r"\[").replace("'", ".")):
        prepare_match.prepare("m-1", "arn:sfn:exec", matches, tasks, ssm)
    assert matches.updates == []  # never marked running, so no runTask is reached
    assert ssm.calls == 0


def test_prepare_match_valid_config_still_marks_running_once():
    matches, tasks = _match("ergo", "nova-pro", {"model_key": "haiku-5-5", "mode": "both_orders"})
    prepare_match.prepare("m-1", None, matches, tasks, FakeSsm())
    assert [u["ExpressionAttributeValues"] for u in matches.updates] == [{":s": "running"}]
