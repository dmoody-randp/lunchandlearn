import io
import json
import zipfile

import pytest
from botocore.stub import ANY

import handler
from common import ids
from conftest import SM_ARN, sample_task

TASKS = "llm-arena-tasks"
MATCHES = "llm-arena-matches"


def valid_task_body(**over):
    body = {
        "name": "  Write a CSV de-dup CLI ",
        "type": "coding",
        "difficulty": "easy",
        "prompt": "Write the tool.",
        "tools": ["python", "files", "files"],
        "check_command": "pytest tests/",
        "rubric": "Prefer clean code.",
    }
    body.update(over)
    return body


# ---------------------------------------------------------------- POST /api/tasks


def test_create_task_minimal(dynamo, s3, call):
    status, task = call("POST", "/api/tasks", valid_task_body(check_command=None, rubric=None))
    assert status == 201
    assert task["task_id"].startswith("t-") and len(task["task_id"]) == 10
    assert task["name"] == "Write a CSV de-dup CLI"
    assert task["tools"] == ["files", "python"]  # deduped, canonical order
    assert task["limits"] == {"max_turns": 40, "timeout_s": 900, "max_tokens": 200000}
    assert task["created_by"] == "user"
    assert task["check_command"] is None
    assert "workspace_s3_key" not in task
    assert s3.objects == {}
    stored = dynamo.plain(TASKS, task["task_id"])
    assert stored == task


def test_create_task_with_limits_and_workspace_zip(dynamo, s3, call):
    files = {"src/app.py": "print('hi')\n", "tests\\test_app.py": "def test_x():\n    pass\n"}
    body = valid_task_body(limits={"max_turns": 10}, workspace_files=files)
    status, task = call("POST", "/api/tasks", body)
    assert status == 201
    assert task["limits"] == {"max_turns": 10, "timeout_s": 900, "max_tokens": 200000}
    key = "tasks/%s/workspace.zip" % task["task_id"]
    assert task["workspace_s3_key"] == key
    with zipfile.ZipFile(io.BytesIO(s3.objects[key])) as zf:
        assert sorted(zf.namelist()) == ["src/app.py", "tests/test_app.py"]
        assert zf.read("src/app.py") == b"print('hi')\n"
    assert dynamo.plain(TASKS, task["task_id"])["workspace_s3_key"] == key


def test_create_task_workspace_at_limit_ok_and_over_limit_rejected(dynamo, s3, call):
    ok_body = valid_task_body(workspace_files={"a.txt": "x" * (200 * 1024 - len("a.txt"))})
    assert call("POST", "/api/tasks", ok_body)[0] == 201
    too_big = valid_task_body(workspace_files={"a.txt": "x" * (200 * 1024 - len("a.txt") + 1)})
    status, body = call("POST", "/api/tasks", too_big)
    assert status == 400 and "200 KB" in body["error"]
    assert len([k for k in s3.objects]) == 1  # nothing written for the rejected one
    assert len(dynamo.tables[TASKS]) == 1


@pytest.mark.parametrize(
    "path", ["", "/etc/passwd", "../x", "a/../b", "a//b", "./a", "a/./b", "a\x00b", "a/"]
)
def test_create_task_rejects_bad_workspace_paths(dynamo, s3, call, path):
    status, body = call("POST", "/api/tasks", valid_task_body(workspace_files={path: "x"}))
    assert status == 400 and "workspace file path" in body["error"]


@pytest.mark.parametrize(
    "over, fragment",
    [
        ({"name": ""}, "name"),
        ({"name": 5}, "name"),
        ({"name": "x" * 201}, "name"),
        ({"prompt": "   "}, "prompt"),
        ({"prompt": None}, "prompt"),
        ({"type": "poetry"}, "type"),
        ({"type": None}, "type"),
        ({"difficulty": "impossible"}, "difficulty"),
        ({"tools": []}, "tools"),
        ({"tools": ["files", "browser"]}, "tools"),
        ({"tools": "files"}, "tools"),
        ({"check_command": 12}, "check_command"),
        ({"rubric": ["x"]}, "rubric"),
        ({"limits": "big"}, "limits"),
        ({"limits": {"max_turns": 0}}, "limits.max_turns"),
        ({"limits": {"timeout_s": "900"}}, "limits.timeout_s"),
        ({"limits": {"max_tokens": True}}, "limits.max_tokens"),
        ({"limits": {"max_turns": 10**6}}, "limits.max_turns"),
        ({"limits": {"bogus": 1}}, "bogus"),
        ({"workspace_files": ["a"]}, "workspace_files"),
        ({"workspace_files": {"a.txt": 5}}, "workspace_files"),
    ],
)
def test_create_task_validation_errors(dynamo, s3, call, over, fragment):
    status, body = call("POST", "/api/tasks", valid_task_body(**over))
    assert status == 400
    assert fragment in body["error"]
    assert dynamo.tables[TASKS] == {} and s3.objects == {}


@pytest.mark.parametrize("raw", [None, "", "{oops", "[1]", '"str"'])
def test_create_task_bad_bodies(dynamo, s3, call, raw):
    status, body = call("POST", "/api/tasks", raw_body=raw)
    assert status == 400 and "error" in body


def test_create_task_accepts_base64_body(dynamo, s3):
    import base64
    from conftest import make_event

    event = make_event("POST", "/api/tasks")
    event["body"] = base64.b64encode(json.dumps(valid_task_body()).encode()).decode()
    event["isBase64Encoded"] = True
    resp = handler.lambda_handler(event, None)
    assert resp["statusCode"] == 201


# --------------------------------------------------------------- POST /api/matches


@pytest.fixture
def fixed_match_id(monkeypatch):
    monkeypatch.setattr(ids, "new_match_id", lambda: "m-0123456789ab")
    return "m-0123456789ab"


def start_ok(sfn, match_id):
    sfn.add_response(
        "start_execution",
        {
            "executionArn": "arn:aws:states:us-east-1:123456789012:execution:llm-arena-match:" + match_id,
            "startDate": "2026-12-16T11:00:00Z",
        },
        expected_params={
            "stateMachineArn": SM_ARN,
            "name": match_id,
            "input": json.dumps({"match_id": match_id}),
        },
    )


def test_create_match_writes_queued_match_and_starts_execution(dynamo, sfn, fixed_match_id, call):
    dynamo.seed(TASKS, sample_task())
    start_ok(sfn, fixed_match_id)
    status, match = call("POST", "/api/matches", {
        "task_id": "t-1a2b3c4d", "red": "ergo", "blue": "opus-5-5",
        "judge_model_key": "sonnet-5-5", "judge_mode": "both_orders",
    })
    sfn.assert_no_pending_responses()  # StartExecution was called exactly once
    assert status == 201
    arn = "arn:aws:states:us-east-1:123456789012:execution:llm-arena-match:" + fixed_match_id
    assert match["match_id"] == fixed_match_id
    assert match["status"] == "queued" and match["gsi_pk"] == "MATCH"
    assert match["task_name"] == "Fix the failing pagination test"
    assert match["red"] == {"model_key": "ergo"} and match["blue"] == {"model_key": "opus-5-5"}
    assert match["judge"] == {"model_key": "sonnet-5-5", "mode": "both_orders"}
    assert match["execution_arn"] == arn and match["error"] is None
    stored = dynamo.plain(MATCHES, fixed_match_id)
    assert stored == match
    assert dynamo.calls.index(("put_item", MATCHES)) < dynamo.calls.index(("update_item", MATCHES))


def test_create_match_defaults_judge_and_accepts_dict_sides(dynamo, sfn, fixed_match_id, call):
    dynamo.seed(TASKS, sample_task())
    start_ok(sfn, fixed_match_id)
    status, match = call("POST", "/api/matches", {
        "task_id": "t-1a2b3c4d", "red": {"model_key": "nova-pro"}, "blue": "haiku-5-5",
    })
    assert status == 201
    assert match["judge"] == {"model_key": "opus-5-5", "mode": "single"}
    assert match["red"] == {"model_key": "nova-pro"}


def test_create_match_rejects_red_equal_blue(dynamo, sfn, call):
    dynamo.seed(TASKS, sample_task())
    status, body = call("POST", "/api/matches",
                        {"task_id": "t-1a2b3c4d", "red": "ergo", "blue": "ergo"})
    assert status == 400
    assert "different" in body["error"]
    assert dynamo.tables[MATCHES] == {}
    sfn.assert_no_pending_responses()  # and StartExecution was never attempted


@pytest.mark.parametrize(
    "over, fragment",
    [
        ({"red": "gpt-9"}, "unknown model key for red"),
        ({"blue": "gpt-9"}, "unknown model key for blue"),
        ({"judge_model_key": "gpt-9"}, "judge_model_key"),
        ({"red": None}, "red is required"),
        ({"blue": ""}, "blue is required"),
        ({"red": 7}, "red is required"),
        ({"judge_mode": "triple"}, "judge_mode"),
        ({"task_id": None}, "task_id is required"),
        ({"task_id": "t-ffffffff"}, "does not exist"),
    ],
)
def test_create_match_validation_errors(dynamo, sfn, call, over, fragment):
    dynamo.seed(TASKS, sample_task())
    body = {"task_id": "t-1a2b3c4d", "red": "ergo", "blue": "opus-5-5"}
    body.update(over)
    status, resp = call("POST", "/api/matches", body)
    assert status == 400
    assert fragment in resp["error"]
    assert dynamo.tables[MATCHES] == {}


def test_create_match_bad_json(dynamo, call):
    assert call("POST", "/api/matches", raw_body="nope")[0] == 400
    assert call("POST", "/api/matches")[0] == 400


def test_create_match_start_execution_failure_marks_match_failed(dynamo, sfn, fixed_match_id, call):
    dynamo.seed(TASKS, sample_task())
    sfn.add_client_error("start_execution", service_error_code="StateMachineDoesNotExist",
                         service_message="no such machine", http_status_code=400)
    status, body = call("POST", "/api/matches",
                        {"task_id": "t-1a2b3c4d", "red": "ergo", "blue": "opus-5-5"})
    assert status == 500 and body == {"error": "failed to start match execution"}
    stored = dynamo.plain(MATCHES, fixed_match_id)
    assert stored["status"] == "failed" and stored["error"] == "failed to start execution"


def test_create_match_uses_unique_execution_name(dynamo, sfn, call):
    dynamo.seed(TASKS, sample_task())
    for _ in range(2):
        sfn.add_response(
            "start_execution",
            {"executionArn": "arn:aws:states:us-east-1:123456789012:execution:llm-arena-match:x",
             "startDate": "2026-12-16T11:00:00Z"},
            expected_params={"stateMachineArn": SM_ARN, "name": ANY, "input": ANY},
        )
    ids_seen = set()
    for _ in range(2):
        status, match = call("POST", "/api/matches",
                             {"task_id": "t-1a2b3c4d", "red": "ergo", "blue": "nova-pro"})
        assert status == 201
        ids_seen.add(match["match_id"])
    assert len(ids_seen) == 2
