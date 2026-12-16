import io
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["JUDGE_RETRY_DELAY_S"] = "0"

import pytest  # noqa: E402
from botocore.exceptions import ClientError  # noqa: E402

import judge  # noqa: E402
from models import MODELS  # noqa: E402


class FakeBedrock:
    """Returns queued replies (str -> text, Exception -> raised) and records requests."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []

    def converse(self, **kw):
        self.requests.append(kw)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return {"output": {"message": {"role": "assistant", "content": [{"text": r}]}}}


def reply(x, y, winner, rationale="because"):
    return json.dumps({"X": {"score": x, "strengths": "s", "weaknesses": "w"},
                       "Y": {"score": y, "strengths": "s", "weaknesses": "w"},
                       "winner": winner, "rationale": rationale})


def result(side, model_key, answer="done", **kw):
    kp = {"turns": 10, "tool_calls": 10, "tool_errors": 1, "input_tokens": 500, "output_tokens": 500,
          "cost_usd": 0.5, "wall_clock_s": 60.0, "check_passed": True, "check_output": "2 passed",
          "files_changed": 1}
    kp.update(kw)
    return {"side": side, "model_key": model_key, "bedrock_id": MODELS[model_key]["bedrock_id"],
            "status": "finished", "final_answer": answer, "kpis": kp}


TASK = {"task_id": "t-1", "prompt": "Write add()", "rubric": "Correctness first.", "check_command": "pytest -q"}


def fixed(first):
    return lambda seq: first


def prompt_of(req):
    return req["messages"][0]["content"][0]["text"]


# ---------------------------------------------------------------- blinding in the prompt

def test_prompt_hides_model_names_everywhere():
    results = {
        "red": result("red", "opus-5-5", answer="I am Claude Opus 5.5 (us.anthropic.claude-opus-5-5), built by Anthropic"),
        "blue": result("blue", "nova-pro", answer="Amazon Nova Pro here: us.amazon.nova-pro-v1:0 / nova-pro"),
    }
    diffs = {"red": "# written by claude-opus-5-5", "blue": "+ # amazon nova pro"}
    results["red"]["kpis"]["check_output"] = "model opus-5-5 passed"
    bedrock = FakeBedrock([reply(70, 60, "X")])
    judge.run_judging(TASK, results, {"model_key": "sonnet-5-5", "mode": "single"}, diffs, bedrock)
    prompt = prompt_of(bedrock.requests[0]).lower()
    for key, m in MODELS.items():
        for name in (key, m["display"], m["bedrock_id"]):
            assert name.lower() not in prompt, name
    assert "anthropic" not in prompt and "claude" not in prompt
    assert "contestant x" in prompt and "contestant y" in prompt
    # the judge model id goes in modelId, never in the prompt body
    assert bedrock.requests[0]["modelId"] == MODELS["sonnet-5-5"]["bedrock_id"]


def test_prompt_does_not_leak_side_names_or_cost():
    results = {"red": result("red", "ergo"), "blue": result("blue", "haiku-5-5")}
    bedrock = FakeBedrock([reply(70, 60, "X")])
    judge.run_judging(TASK, results, {"model_key": "opus-5-5", "mode": "single"}, {}, bedrock)
    prompt = prompt_of(bedrock.requests[0])
    assert "cost" not in prompt.lower()
    assert "Contestant X" in prompt and "Contestant Y" in prompt


def test_mapping_is_random_and_scores_are_deblinded():
    results = {"red": result("red", "ergo", answer="RED-ANSWER"), "blue": result("blue", "haiku-5-5", answer="BLUE-ANSWER")}
    seen = set()
    for _ in range(40):
        bedrock = FakeBedrock([reply(90, 10, "X")])  # judge always likes X
        v = judge.run_judging(TASK, results, {"model_key": "opus-5-5", "mode": "single"}, {}, bedrock)
        x_side = v["blinding"]["X"]
        seen.add(x_side)
        # X's answer is presented under "Contestant X"
        p = prompt_of(bedrock.requests[0])
        x_pos = p.index("=== Contestant X ===")
        expected = "RED-ANSWER" if x_side == "red" else "BLUE-ANSWER"
        assert expected in p[x_pos:p.index("=== Contestant Y ===")]
        assert v["rubric_score"][x_side] == 90 and v["rubric_score"]["blue" if x_side == "red" else "red"] == 10
    assert seen == {"red", "blue"}


# ---------------------------------------------------------------- parsing / retry / fallback

def test_parse_extracts_first_json_object_from_noisy_text():
    text = "Sure! Here you go:\n```json\n" + reply(80, 55, "X", "x better") + "\n```\nHope that helps {not json}"
    p = judge.parse_judgement(text)
    assert p["X"]["score"] == 80 and p["Y"]["score"] == 55 and p["winner"] == "X"


def test_parse_skips_unrelated_leading_object():
    text = '{"note": 1} then ' + reply(40, 60, "Y")
    assert judge.parse_judgement(text)["winner"] == "Y"


def test_parse_clamps_and_normalises():
    raw = json.dumps({"X": {"score": "150"}, "Y": {"score": -5}, "winner": "tie", "rationale": "r"})
    p = judge.parse_judgement(raw)
    assert p["X"]["score"] == 100 and p["Y"]["score"] == 0 and p["winner"] == "draw"


def test_parse_derives_missing_winner_from_scores():
    raw = json.dumps({"X": {"score": 30}, "Y": {"score": 60}})
    assert judge.parse_judgement(raw)["winner"] == "Y"


@pytest.mark.parametrize("bad", ["", "no json here", "{\"X\": 1}", "{\"X\": {\"score\": \"abc\"}, \"Y\": {\"score\": 1}}"])
def test_parse_rejects_garbage(bad):
    with pytest.raises(ValueError):
        judge.parse_judgement(bad)


def test_retry_once_then_succeed():
    bedrock = FakeBedrock(["not json at all", reply(70, 60, "X")])
    out = judge.judge_once(bedrock, "id", "PROMPT")
    assert out["fallback"] is False and out["attempts"] == 2
    assert len(bedrock.requests) == 2
    assert "could not be parsed" in prompt_of(bedrock.requests[1])
    assert prompt_of(bedrock.requests[1]).startswith("PROMPT")


def test_api_error_is_retried():
    err = ClientError({"Error": {"Code": "ThrottlingException", "Message": "slow"}}, "Converse")
    bedrock = FakeBedrock([err, reply(70, 60, "X")])
    out = judge.judge_once(bedrock, "id", "P")
    assert out["fallback"] is False and out["attempts"] == 2


def test_fallback_50_50_after_failed_retry():
    results = {"red": result("red", "ergo"), "blue": result("blue", "haiku-5-5")}
    bedrock = FakeBedrock(["garbage", "still garbage"])
    v = judge.run_judging(TASK, results, {"model_key": "opus-5-5", "mode": "single"}, {}, bedrock)
    assert len(bedrock.requests) == 2  # exactly one retry
    assert v["rubric_score"] == {"red": 50.0, "blue": 50.0}
    assert "could not be parsed" in v["rationale"] and "50/50" in v["rationale"]
    assert v["raw_judgements"][0]["fallback"] is True
    # identical results + 50/50 rubric -> draw
    assert v["winner"] == "draw"


def test_fallback_after_two_api_errors():
    err = ClientError({"Error": {"Code": "ThrottlingException", "Message": "slow"}}, "Converse")
    out = judge.judge_once(FakeBedrock([err, err]), "id", "P")
    assert out["fallback"] is True
    assert out["parsed"]["X"]["score"] == out["parsed"]["Y"]["score"] == 50.0


# ---------------------------------------------------------------- modes and decision

def test_single_mode_winner_by_total_and_verdict_shape():
    results = {"red": result("red", "ergo"), "blue": result("blue", "haiku-5-5")}
    bedrock = FakeBedrock([reply(90, 40, "X")])
    v = judge.run_judging(TASK, results, {"model_key": "opus-5-5", "mode": "single"}, {}, bedrock, chooser=fixed("red"))
    assert len(bedrock.requests) == 1
    assert v["blinding"] == {"X": "red", "Y": "blue"}
    assert v["winner"] == "red"
    assert v["mode"] == "single" and v["judge_model_key"] == "opus-5-5"
    assert v["rubric_score"] == {"red": 90.0, "blue": 40.0}
    assert v["kpi_score"] == {"red": 100.0, "blue": 100.0}
    assert v["total"] == {"red": 95.0, "blue": 70.0}
    assert "De-blinded: X=red, Y=blue" in v["rationale"]
    json.dumps(v)


def test_single_mode_total_within_one_point_is_draw():
    results = {"red": result("red", "ergo"), "blue": result("blue", "haiku-5-5")}
    bedrock = FakeBedrock([reply(80, 79, "X")])  # total diff 0.5
    v = judge.run_judging(TASK, results, {"mode": "single"}, {}, bedrock, chooser=fixed("red"))
    assert v["winner"] == "draw"
    assert v["judge_model_key"] == "opus-5-5"  # default judge


def test_both_orders_swaps_and_averages():
    results = {"red": result("red", "ergo"), "blue": result("blue", "haiku-5-5")}
    # call 1: X=red,Y=blue -> red 80, blue 60. call 2: X=blue,Y=red -> blue 70, red 90
    bedrock = FakeBedrock([reply(80, 60, "X"), reply(70, 90, "Y")])
    v = judge.run_judging(TASK, results, {"mode": "both_orders"}, {}, bedrock, chooser=fixed("red"))
    assert len(bedrock.requests) == 2
    assert [r["mapping"] for r in v["raw_judgements"]] == [{"X": "red", "Y": "blue"}, {"X": "blue", "Y": "red"}]
    # presentation order swapped: call 2 presents blue's answer first
    assert v["rubric_score"] == {"red": 85.0, "blue": 65.0}
    assert v["winner"] == "red"


def test_both_orders_presentation_order_swapped():
    results = {"red": result("red", "ergo", answer="RED-ANSWER"), "blue": result("blue", "haiku-5-5", answer="BLUE-ANSWER")}
    bedrock = FakeBedrock([reply(80, 60, "X"), reply(80, 60, "X")])
    judge.run_judging(TASK, results, {"mode": "both_orders"}, {}, bedrock, chooser=fixed("red"))
    p1, p2 = (prompt_of(r) for r in bedrock.requests)
    assert p1.index("RED-ANSWER") < p1.index("BLUE-ANSWER")
    assert p2.index("BLUE-ANSWER") < p2.index("RED-ANSWER")


def test_both_orders_disagreement_within_2_points_is_draw():
    results = {"red": result("red", "ergo"), "blue": result("blue", "haiku-5-5")}
    # position bias: judge says X both times -> call1 red wins, call2 blue wins
    # rubric avg: red (80+60)/2 = 70 ; blue (60+80)/2 = 70 -> totals equal
    bedrock = FakeBedrock([reply(80, 60, "X"), reply(80, 60, "X")])
    v = judge.run_judging(TASK, results, {"mode": "both_orders"}, {}, bedrock, chooser=fixed("red"))
    assert [r["winner_side"] for r in v["raw_judgements"]] == ["red", "blue"]
    assert v["winner"] == "draw"
    assert "disagreed" in v["rationale"]


def test_both_orders_disagreement_with_totals_1_5_apart_is_draw():
    results = {"red": result("red", "ergo"), "blue": result("blue", "haiku-5-5")}
    # call1 (X=red): red 76 / blue 70, winner red. call2 (X=blue): blue 74 / red 74, winner blue.
    # rubric red 75, blue 72 -> total diff 1.5 (>= 1.0, so a plain winner by totals) but winners split -> draw
    bedrock = FakeBedrock([reply(76, 70, "X"), reply(74, 74, "X")])
    v = judge.run_judging(TASK, results, {"mode": "both_orders"}, {}, bedrock, chooser=fixed("red"))
    assert v["total"]["red"] - v["total"]["blue"] == pytest.approx(1.5)
    assert v["winner"] == "draw"


def test_both_orders_disagreement_beyond_2_points_uses_totals():
    results = {"red": result("red", "ergo"), "blue": result("blue", "haiku-5-5")}
    # winners split but rubric red 78.5 vs blue 70 -> total diff 4.25 -> red
    bedrock = FakeBedrock([reply(80, 60, "X"), reply(80, 77, "X")])
    v = judge.run_judging(TASK, results, {"mode": "both_orders"}, {}, bedrock, chooser=fixed("red"))
    assert [r["winner_side"] for r in v["raw_judgements"]] == ["red", "blue"]
    assert v["winner"] == "red"


def test_both_orders_agreement_not_draw_even_if_close():
    results = {"red": result("red", "ergo"), "blue": result("blue", "haiku-5-5")}
    # both calls favour red; rubric red 81, blue 79 -> total diff 1.0 -> not < 1.0 -> red wins
    bedrock = FakeBedrock([reply(82, 78, "X"), reply(76, 80, "Y")])
    v = judge.run_judging(TASK, results, {"mode": "both_orders"}, {}, bedrock, chooser=fixed("red"))
    assert [r["winner_side"] for r in v["raw_judgements"]] == ["red", "red"]
    assert v["winner"] == "red"


def test_decide_unit():
    assert judge.decide({"red": 70, "blue": 60}) == "red"
    assert judge.decide({"red": 60, "blue": 70}) == "blue"
    assert judge.decide({"red": 60.0, "blue": 60.99}) == "draw"
    assert judge.decide({"red": 60.0, "blue": 61.0}) == "blue"
    assert judge.decide({"red": 70, "blue": 69}, ["red", "blue"]) == "draw"
    assert judge.decide({"red": 70, "blue": 60}, ["red", "blue"]) == "red"


def test_invalid_mode_and_unknown_judge_model():
    with pytest.raises(ValueError):
        judge.run_judging(TASK, {}, {"mode": "triple"}, {}, FakeBedrock([]))
    with pytest.raises(ValueError):
        judge.run_judging(TASK, {}, {"model_key": "gpt-9"}, {}, FakeBedrock([]))


# ---------------------------------------------------------------- lambda wiring

class FakeS3:
    def __init__(self, objects):
        self.objects = dict(objects)
        self.puts = {}

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey", "Message": "x"}}, "GetObject")
        data = self.objects[Key].encode()
        return {"Body": io.BytesIO(data)}

    def put_object(self, Bucket, Key, Body, ContentType=None):
        self.puts[(Bucket, Key)] = Body


def test_run_judge_reads_diffs_truncates_and_writes_verdict_json():
    big = "+" + "x" * (50 * 1024)
    s3 = FakeS3({"matches/m-1/red/workspace.diff": big})  # blue diff missing
    bedrock = FakeBedrock([reply(60, 50, "X")])
    event = {"match_id": "m-1", "task": TASK, "judge": {"mode": "single"},
             "results": {"red": result("red", "ergo"), "blue": result("blue", "haiku-5-5")}}
    v = judge.run_judge(event, s3, bedrock, "bkt", chooser=fixed("red"))
    prompt = prompt_of(bedrock.requests[0])
    assert "[truncated]" in prompt
    assert len(prompt) < 40 * 1024
    assert "(no changes recorded)" in prompt
    body = s3.puts[("bkt", "matches/m-1/verdict.json")]
    assert json.loads(body) == v
