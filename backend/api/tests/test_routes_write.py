import base64
import io
import json
import zipfile
from types import SimpleNamespace

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError
from botocore.stub import ANY

import handler
from common import ids
from conftest import SM_ARN, make_event, sample_task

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


def test_create_match_uses_unique_execution_name(dynamo, sfn, monkeypatch, call):
    dynamo.seed(TASKS, sample_task())
    for _ in range(2):
        sfn.add_response(
            "start_execution",
            {"executionArn": "arn:aws:states:us-east-1:123456789012:execution:llm-arena-match:x",
             "startDate": "2026-12-16T11:00:00Z"},
            expected_params={"stateMachineArn": SM_ARN, "name": ANY, "input": ANY},
        )
    real = handler._sfn
    names = []

    def recording_start(**kwargs):
        names.append(kwargs["name"])
        return real.start_execution(**kwargs)

    monkeypatch.setattr(handler, "_sfn", SimpleNamespace(start_execution=recording_start))
    ids_seen = set()
    for _ in range(2):
        status, match = call("POST", "/api/matches",
                             {"task_id": "t-1a2b3c4d", "red": "ergo", "blue": "nova-pro"})
        assert status == 201
        assert names[-1] == match["match_id"]
        ids_seen.add(match["match_id"])
    assert len(ids_seen) == 2
    assert len(names) == 2 and set(names) == ids_seen


# ------------------------------------------------- hardening: create_match failures

ARN = "arn:aws:states:us-east-1:123456789012:execution:llm-arena-match:" + "m-0123456789ab"
MATCH_BODY = {"task_id": "t-1a2b3c4d", "red": "ergo", "blue": "opus-5-5"}


class BrokenSfn:
    """Stub Step Functions client whose StartExecution raises a BotoCoreError."""

    def start_execution(self, **kwargs):
        raise EndpointConnectionError(endpoint_url="https://states.invalid")


def test_create_match_botocore_error_on_start_marks_match_failed(
    dynamo, monkeypatch, fixed_match_id, call
):
    dynamo.seed(TASKS, sample_task())
    monkeypatch.setattr(handler, "_sfn", BrokenSfn())
    status, body = call("POST", "/api/matches", MATCH_BODY)
    assert status == 500 and body == {"error": "failed to start match execution"}
    stored = dynamo.plain(MATCHES, fixed_match_id)
    assert stored["status"] == "failed" and stored["error"] == "failed to start execution"


def test_create_match_mark_failed_error_still_returns_original_500(
    dynamo, monkeypatch, fixed_match_id, call
):
    dynamo.seed(TASKS, sample_task())
    monkeypatch.setattr(handler, "_sfn", BrokenSfn())
    dynamo.fail["update_item"] = EndpointConnectionError(endpoint_url="https://dynamodb.invalid")
    status, body = call("POST", "/api/matches", MATCH_BODY)
    assert status == 500 and body == {"error": "failed to start match execution"}
    assert ("update_item", MATCHES) in dynamo.calls  # _mark_failed was attempted
    assert dynamo.plain(MATCHES, fixed_match_id)["status"] == "queued"  # and failed silently


def test_create_match_mark_failed_clienterror_still_returns_original_500(
    dynamo, sfn, fixed_match_id, call
):
    dynamo.seed(TASKS, sample_task())
    sfn.add_client_error("start_execution", service_error_code="StateMachineDoesNotExist",
                         service_message="no such machine", http_status_code=400)
    dynamo.fail["update_item"] = ClientError(
        {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "slow"}}, "UpdateItem"
    )
    status, body = call("POST", "/api/matches", MATCH_BODY)
    assert status == 500 and body == {"error": "failed to start match execution"}


@pytest.mark.parametrize(
    "error",
    [
        EndpointConnectionError(endpoint_url="https://dynamodb.invalid"),
        ClientError({"Error": {"Code": "InternalServerError", "Message": "boom"}}, "UpdateItem"),
    ],
)
def test_create_match_execution_arn_update_failure_is_best_effort(
    dynamo, sfn, fixed_match_id, call, error
):
    dynamo.seed(TASKS, sample_task())
    start_ok(sfn, fixed_match_id)
    dynamo.fail["update_item"] = error
    status, match = call("POST", "/api/matches", MATCH_BODY)
    assert status == 201
    assert match["execution_arn"] == ARN and match["status"] == "queued"
    assert dynamo.plain(MATCHES, fixed_match_id)["execution_arn"] is None  # row not updated
    sfn.assert_no_pending_responses()


# ------------------------------------------------------------- created_by principal


def test_create_task_and_match_store_authorizer_sub_as_created_by(
    dynamo, s3, sfn, fixed_match_id, call
):
    auth = {"lambda": {"sub": "alice@example.com"}}
    status, task = call("POST", "/api/tasks", valid_task_body(), authorizer=auth)
    assert status == 201 and task["created_by"] == "alice@example.com"
    assert dynamo.plain(TASKS, task["task_id"])["created_by"] == "alice@example.com"

    start_ok(sfn, fixed_match_id)
    body = dict(MATCH_BODY, task_id=task["task_id"])
    status, match = call("POST", "/api/matches", body, authorizer=auth)
    assert status == 201 and match["created_by"] == "alice@example.com"
    assert dynamo.plain(MATCHES, fixed_match_id)["created_by"] == "alice@example.com"


@pytest.mark.parametrize(
    "authorizer",
    [None, {}, {"lambda": None}, {"lambda": {}}, {"lambda": {"sub": ""}}, {"lambda": {"sub": 7}},
     {"lambda": "alice"}, "alice"],
)
def test_created_by_falls_back_to_user_for_missing_or_odd_authorizer(
    dynamo, s3, sfn, fixed_match_id, call, authorizer
):
    status, task = call("POST", "/api/tasks", valid_task_body(), authorizer=authorizer)
    assert status == 201 and task["created_by"] == "user"
    start_ok(sfn, fixed_match_id)
    status, match = call("POST", "/api/matches", dict(MATCH_BODY, task_id=task["task_id"]),
                         authorizer=authorizer)
    assert status == 201 and match["created_by"] == "user"


def test_principal_tolerates_non_dict_request_context():
    assert handler._principal({}) == "user"
    assert handler._principal({"requestContext": None}) == "user"


# ------------------------------------------------- hardening: create_task validation


def test_create_task_duplicate_workspace_path_after_normalisation(dynamo, s3, call):
    files = {"src/a.py": "x", "src\\a.py": "y"}
    status, body = call("POST", "/api/tasks", valid_task_body(workspace_files=files))
    assert status == 400 and "duplicate" in body["error"]
    assert s3.put_calls == [] and s3.objects == {}
    assert not [c for c in dynamo.calls if c[0] == "put_item"]
    assert dynamo.tables[TASKS] == {}


def test_create_task_workspace_limit_counts_bytes_not_characters(dynamo, s3, call):
    content = "\u20ac" * 70000  # 70,000 chars (< 200 KB) but 210,000 bytes (> 200 KB)
    assert len(content) < handler.MAX_WORKSPACE_BYTES < len(content.encode("utf-8"))
    status, body = call("POST", "/api/tasks", valid_task_body(workspace_files={"a.txt": content}))
    assert status == 400 and "200 KB" in body["error"]
    assert s3.put_calls == [] and dynamo.tables[TASKS] == {}


@pytest.mark.parametrize("field", sorted(handler.LIMIT_BOUNDS))
def test_create_task_limit_boundaries(dynamo, s3, call, field):
    low, high = handler.LIMIT_BOUNDS[field]
    for value in (low, high):
        status, task = call("POST", "/api/tasks", valid_task_body(limits={field: value}))
        assert status == 201 and task["limits"][field] == value
    for value in (low - 1, high + 1):
        status, body = call("POST", "/api/tasks", valid_task_body(limits={field: value}))
        assert status == 400 and "limits.%s" % field in body["error"]
    assert len(dynamo.tables[TASKS]) == 2


@pytest.mark.parametrize(
    "field, max_len",
    [
        ("prompt", handler.MAX_PROMPT_LEN),
        ("rubric", handler.MAX_RUBRIC_LEN),
        ("check_command", handler.MAX_CHECK_COMMAND_LEN),
    ],
)
def test_create_task_field_length_boundaries(dynamo, s3, call, field, max_len):
    status, task = call("POST", "/api/tasks", valid_task_body(**{field: "x" * max_len}))
    assert status == 201 and task[field] == "x" * max_len
    status, body = call("POST", "/api/tasks", valid_task_body(**{field: "x" * (max_len + 1)}))
    assert status == 400 and field in body["error"] and str(max_len) in body["error"]
    assert len(dynamo.tables[TASKS]) == 1


@pytest.mark.parametrize("field", ["rubric", "check_command"])
def test_create_task_whitespace_only_optional_text_stored_as_none(dynamo, s3, call, field):
    status, task = call("POST", "/api/tasks", valid_task_body(**{field: "  \n\t "}))
    assert status == 201 and task[field] is None
    assert dynamo.plain(TASKS, task["task_id"])[field] is None


def test_create_task_agentic_hard_with_empty_workspace_and_null_limits(dynamo, s3, call):
    body = valid_task_body(type="agentic", difficulty="hard", workspace_files={}, limits=None)
    status, task = call("POST", "/api/tasks", body)
    assert status == 201
    assert task["type"] == "agentic" and task["difficulty"] == "hard"
    assert task["limits"] == {"max_turns": 40, "timeout_s": 900, "max_tokens": 200000}
    assert "workspace_s3_key" not in task
    assert s3.put_calls == []


def test_create_task_workspace_null_creates_no_zip(dynamo, s3, call):
    status, task = call("POST", "/api/tasks", valid_task_body(workspace_files=None))
    assert status == 201 and "workspace_s3_key" not in task and s3.put_calls == []


# ------------------------------------------------- hardening: create_task failures


def test_create_task_put_object_failure_is_500_with_no_task_row(dynamo, s3, call):
    s3.put_error = ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "PutObject")
    status, body = call("POST", "/api/tasks", valid_task_body(workspace_files={"a.py": "x"}))
    assert status == 500 and body == {"error": "internal server error"}
    assert dynamo.tables[TASKS] == {}
    assert not [c for c in dynamo.calls if c[0] == "put_item"]
    assert s3.delete_calls == []  # nothing was uploaded, so nothing to clean up


def test_create_task_put_item_failure_deletes_orphaned_zip(dynamo, s3, call):
    dynamo.fail["put_item"] = ClientError(
        {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "slow"}}, "PutItem"
    )
    status, body = call("POST", "/api/tasks", valid_task_body(workspace_files={"a.py": "x"}))
    assert status == 500 and body == {"error": "internal server error"}
    assert len(s3.put_calls) == 1 and s3.delete_calls == s3.put_calls
    assert s3.objects == {}
    assert dynamo.tables[TASKS] == {}


def test_create_task_put_item_failure_without_workspace_deletes_nothing(dynamo, s3, call):
    dynamo.fail["put_item"] = EndpointConnectionError(endpoint_url="https://dynamodb.invalid")
    status, _ = call("POST", "/api/tasks", valid_task_body())
    assert status == 500
    assert s3.put_calls == [] and s3.delete_calls == []


@pytest.mark.parametrize(
    "delete_error",
    [
        ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "DeleteObject"),
        EndpointConnectionError(endpoint_url="https://s3.invalid"),
    ],
)
def test_create_task_orphan_delete_failure_is_best_effort(dynamo, s3, call, delete_error):
    dynamo.fail["put_item"] = ClientError(
        {"Error": {"Code": "InternalServerError", "Message": "boom"}}, "PutItem"
    )
    s3.delete_error = delete_error
    status, body = call("POST", "/api/tasks", valid_task_body(workspace_files={"a.py": "x"}))
    assert status == 500 and body == {"error": "internal server error"}  # original error, not delete's
    assert len(s3.delete_calls) == 1


def test_create_task_id_collision_is_500_and_existing_row_untouched(dynamo, s3, monkeypatch, call):
    existing = sample_task("t-deadbeef", name="Existing")
    dynamo.seed(TASKS, existing)
    monkeypatch.setattr(ids, "new_task_id", lambda: "t-deadbeef")
    status, body = call("POST", "/api/tasks", valid_task_body())
    assert status == 500 and body == {"error": "internal server error"}
    assert dynamo.plain(TASKS, "t-deadbeef") == existing  # conditional put refused to overwrite
    assert s3.put_calls == []


def test_create_match_id_collision_is_500_and_never_starts_execution(dynamo, sfn, monkeypatch, call):
    existing = {"match_id": "m-0123456789ab", "gsi_pk": "MATCH", "status": "complete",
                "created_at": "2026-12-16T11:00:00.000Z"}
    dynamo.seed(MATCHES, existing)
    dynamo.seed(TASKS, sample_task())
    monkeypatch.setattr(ids, "new_match_id", lambda: "m-0123456789ab")
    status, body = call("POST", "/api/matches", MATCH_BODY)
    assert status == 500 and body == {"error": "internal server error"}
    assert dynamo.plain(MATCHES, "m-0123456789ab") == existing
    sfn.assert_no_pending_responses()


# ------------------------------------------------------------- parse_json_body


def _b64_event(raw_bytes):
    event = make_event("POST", "/api/tasks")
    event["body"] = base64.b64encode(raw_bytes).decode()
    event["isBase64Encoded"] = True
    return event


def test_parse_json_body_rejects_invalid_base64(dynamo, s3):
    event = make_event("POST", "/api/tasks")
    event["body"] = "!!!not-base64!!"
    event["isBase64Encoded"] = True
    resp = handler.lambda_handler(event, None)
    assert resp["statusCode"] == 400 and "base64" in json.loads(resp["body"])["error"]
    with pytest.raises(handler.ApiError) as excinfo:
        handler.parse_json_body(event)
    assert excinfo.value.status == 400


def test_parse_json_body_rejects_invalid_utf8(dynamo, s3):
    resp = handler.lambda_handler(_b64_event(b'{"name": "\xff\xfe"}'), None)
    assert resp["statusCode"] == 400 and "utf-8" in json.loads(resp["body"])["error"]
    assert dynamo.tables[TASKS] == {}
