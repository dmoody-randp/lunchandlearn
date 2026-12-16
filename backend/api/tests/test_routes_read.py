import json

import pytest

from conftest import BUCKET, sample_match, sample_task

TASKS = "llm-arena-tasks"
MATCHES = "llm-arena-matches"
RATINGS = "llm-arena-ratings"


def test_health(call):
    assert call("GET", "/api/health") == (200, {"ok": True})


def test_unknown_route_and_wrong_method(call):
    assert call("GET", "/api/nope")[0] == 404
    status, body = call("DELETE", "/api/tasks")
    assert status == 404 and "error" in body


def test_options_returns_cors(dynamo):
    import handler
    from conftest import make_event

    resp = handler.lambda_handler(make_event("OPTIONS", "/api/tasks"), None)
    assert resp["statusCode"] == 204
    assert resp["headers"]["Access-Control-Allow-Origin"] == "*"


def test_models_merges_ratings_with_default_elo(dynamo, call):
    dynamo.seed(RATINGS, {"model_key": "ergo", "elo": 1523.5, "wins": 3, "losses": 1,
                          "draws": 0, "matches": 4, "updated_at": "2026-12-16T00:00:00Z"})
    status, body = call("GET", "/api/models")
    assert status == 200
    assert [m["model_key"] for m in body] == [
        "ergo", "opus-5-5", "sonnet-5-5", "haiku-5-5", "nova-pro", "nova-2-lite"
    ]
    ergo, opus = body[0], body[1]
    assert ergo["display"] == "Amazon Ergo-1.0"
    assert ergo["bedrock_id"] == "us.amazon.ergo-1.0"
    assert ergo["elo"] == 1523.5 and ergo["wins"] == 3 and ergo["win_pct"] == 75.0
    assert opus["elo"] == 1500.0 and opus["matches"] == 0 and opus["win_pct"] == 0.0
    assert opus["price_in"] == 15.0 and opus["price_out"] == 75.0


def test_leaderboard_sorted_desc_with_default_elo_and_win_pct(dynamo, call):
    dynamo.seed(RATINGS, {"model_key": "haiku-5-5", "elo": 1480, "wins": 1, "losses": 2,
                          "draws": 0, "matches": 3})
    dynamo.seed(RATINGS, {"model_key": "opus-5-5", "elo": 1620.25, "wins": 2, "losses": 0,
                          "draws": 1, "matches": 3})
    dynamo.seed(RATINGS, {"model_key": "legacy-model", "elo": 9999, "wins": 0, "losses": 0,
                          "draws": 0, "matches": 0})
    status, rows = call("GET", "/api/leaderboard")
    assert status == 200
    assert [r["model_key"] for r in rows] == [
        "opus-5-5", "ergo", "nova-2-lite", "nova-pro", "sonnet-5-5", "haiku-5-5"
    ]
    assert rows[0]["elo"] == 1620.25 and rows[0]["win_pct"] == 66.7
    # models without a rating row show elo 1500
    assert all(r["elo"] == 1500.0 for r in rows[1:5])
    assert rows[-1]["elo"] == 1480.0 and rows[-1]["win_pct"] == 33.3


def test_list_tasks_follows_scan_pagination(dynamo, call):
    dynamo.scan_page_size = 1
    dynamo.seed(TASKS, sample_task("t-00000002", created_at="2026-12-16T12:00:00.000Z"))
    dynamo.seed(TASKS, sample_task("t-00000001"))
    status, body = call("GET", "/api/tasks")
    assert status == 200
    assert [t["task_id"] for t in body] == ["t-00000001", "t-00000002"]
    assert body[0]["limits"]["max_turns"] == 40


def test_get_task_found_and_missing(dynamo, call):
    dynamo.seed(TASKS, sample_task())
    status, body = call("GET", "/api/tasks/t-1a2b3c4d")
    assert status == 200 and body["name"] == "Fix the failing pagination test"
    assert body["workspace_s3_key"] == "tasks/t-1a2b3c4d/workspace.zip"
    status, body = call("GET", "/api/tasks/t-ffffffff")
    assert status == 404 and body == {"error": "task not found"}


def test_list_matches_latest_50_desc_and_slimmed(dynamo, call):
    for i in range(55):
        dynamo.seed(MATCHES, sample_match("m-%012d" % i, created_at="2026-12-16T11:%02d:00.000Z" % i))
    dynamo.seed(MATCHES, sample_match(
        "m-bigbigbigbig", created_at="2026-12-16T12:30:00.000Z", status="complete",
        results={"red": {"status": "finished", "final_answer": "x" * 100,
                         "check_output": "y", "kpis": {"turns": 3}}},
        verdict={"winner": "red", "raw_judgements": [{"big": 1}], "rationale": "r"},
    ))
    status, body = call("GET", "/api/matches")
    assert status == 200
    assert len(body) == 50
    assert body[0]["match_id"] == "m-bigbigbigbig"
    stamps = [m["created_at"] for m in body]
    assert stamps == sorted(stamps, reverse=True)
    assert "raw_judgements" not in body[0]["verdict"] and body[0]["verdict"]["rationale"] == "r"
    assert body[0]["results"]["red"] == {"status": "finished", "kpis": {"turns": 3}}
    assert ("query", MATCHES, "by_created") in dynamo.calls


def test_get_match_missing(dynamo, call):
    status, body = call("GET", "/api/matches/m-000000000000")
    assert status == 404 and body == {"error": "match not found"}


def test_get_match_complete_has_no_progress_and_no_s3_reads(dynamo, s3, call):
    dynamo.seed(MATCHES, sample_match(status="complete", elo_delta={"red": 12.3, "blue": -12.3}))
    status, body = call("GET", "/api/matches/m-aaaaaaaaaaaa")
    assert status == 200
    assert "progress" not in body
    assert body["elo_delta"] == {"red": 12.3, "blue": -12.3}
    assert s3.get_calls == []  # a finished match never touches S3


def test_get_match_running_merges_progress_json(dynamo, s3, call):
    dynamo.seed(MATCHES, sample_match(status="running"))
    progress = {"turns": 4, "tool_calls": 6, "tokens": 1234, "last_action": "run_shell",
                "updated_at": "2026-12-16T11:00:03Z"}
    s3.put_text("matches/m-aaaaaaaaaaaa/red/progress.json", json.dumps(progress))
    status, body = call("GET", "/api/matches/m-aaaaaaaaaaaa")
    assert status == 200
    assert body["progress"]["red"] == progress
    assert body["progress"]["blue"] is None  # blue has not written progress yet


def test_get_match_running_tolerates_s3_errors_and_bad_json(dynamo, s3, call):
    dynamo.seed(MATCHES, sample_match(status="running"))
    s3.put_text("matches/m-aaaaaaaaaaaa/red/progress.json", "{not json")
    s3.put_text("matches/m-aaaaaaaaaaaa/blue/progress.json", "[1,2]")
    status, body = call("GET", "/api/matches/m-aaaaaaaaaaaa")
    assert status == 200 and body["progress"] == {"red": None, "blue": None}
    s3.fail_with = "AccessDenied"
    status, body = call("GET", "/api/matches/m-aaaaaaaaaaaa")
    assert status == 200 and body["progress"] == {"red": None, "blue": None}


def test_transcript_returns_last_500_events(dynamo, s3, call):
    dynamo.seed(MATCHES, sample_match())
    lines = [json.dumps({"t": "2026-12-16T11:00:00Z", "type": "model", "n": i}) for i in range(700)]
    s3.put_text("matches/m-aaaaaaaaaaaa/blue/transcript.jsonl", "\n".join(lines) + "\n")
    status, body = call("GET", "/api/matches/m-aaaaaaaaaaaa/transcript/blue")
    assert status == 200
    assert len(body) == 500
    assert body[0]["n"] == 200 and body[-1]["n"] == 699


def test_transcript_short_file_blank_and_corrupt_lines(dynamo, s3, call):
    dynamo.seed(MATCHES, sample_match())
    s3.put_text("matches/m-aaaaaaaaaaaa/red/transcript.jsonl",
                '{"type":"model","n":1}\n\n   \nnot-json\n{"type":"check","n":2}')
    status, body = call("GET", "/api/matches/m-aaaaaaaaaaaa/transcript/red")
    assert status == 200
    assert [e.get("n") for e in body] == [1, None, 2]
    assert body[1] == {"type": "raw", "line": "not-json"}


def test_transcript_not_yet_written_is_empty_list(dynamo, s3, call):
    dynamo.seed(MATCHES, sample_match())
    assert call("GET", "/api/matches/m-aaaaaaaaaaaa/transcript/red") == (200, [])


def test_transcript_bad_side_and_missing_match(dynamo, s3, call):
    dynamo.seed(MATCHES, sample_match())
    status, body = call("GET", "/api/matches/m-aaaaaaaaaaaa/transcript/green")
    assert status == 400 and "side" in body["error"]
    status, body = call("GET", "/api/matches/m-000000000000/transcript/red")
    assert status == 404


def test_unexpected_error_is_500_without_leaking_details(dynamo, monkeypatch, call):
    import handler

    def boom(*a, **k):
        raise RuntimeError("secret internals")

    monkeypatch.setattr(handler.ddb, "scan_all", boom)
    status, body = call("GET", "/api/tasks")
    assert status == 500 and body == {"error": "internal server error"}
    assert BUCKET  # keep conftest import used


# ------------------------------------------------- hardening: progress / transcript


def _client_error(code):
    from botocore.exceptions import ClientError

    return ClientError({"Error": {"Code": code, "Message": code}}, "GetObject")


def test_get_match_running_tolerates_botocore_error_on_progress(dynamo, monkeypatch, call):
    import handler
    from botocore.exceptions import EndpointConnectionError

    class BrokenS3:
        def get_object(self, **kwargs):
            raise EndpointConnectionError(endpoint_url="https://s3.invalid")

    monkeypatch.setattr(handler, "_s3", BrokenS3())
    dynamo.seed(MATCHES, sample_match(status="running"))
    status, body = call("GET", "/api/matches/m-aaaaaaaaaaaa")
    assert status == 200 and body["progress"] == {"red": None, "blue": None}


def test_get_match_running_reads_progress_for_both_sides(dynamo, s3, call):
    dynamo.seed(MATCHES, sample_match(status="running"))
    call("GET", "/api/matches/m-aaaaaaaaaaaa")
    assert s3.get_calls == [
        "matches/m-aaaaaaaaaaaa/red/progress.json",
        "matches/m-aaaaaaaaaaaa/blue/progress.json",
    ]


def test_transcript_non_missing_s3_error_is_500(dynamo, s3, call):
    dynamo.seed(MATCHES, sample_match())
    s3.fail_with = "AccessDenied"
    status, body = call("GET", "/api/matches/m-aaaaaaaaaaaa/transcript/red")
    assert status == 500 and body == {"error": "internal server error"}


def test_transcript_botocore_error_is_500(dynamo, monkeypatch, call):
    import handler
    from botocore.exceptions import EndpointConnectionError

    class BrokenS3:
        def get_object(self, **kwargs):
            raise EndpointConnectionError(endpoint_url="https://s3.invalid")

    monkeypatch.setattr(handler, "_s3", BrokenS3())
    dynamo.seed(MATCHES, sample_match())
    status, body = call("GET", "/api/matches/m-aaaaaaaaaaaa/transcript/red")
    assert status == 500 and body == {"error": "internal server error"}


@pytest.mark.parametrize("code", ["NoSuchKey", "404", "NotFound"])
def test_transcript_missing_key_codes_return_empty_list(dynamo, s3, call, code):
    dynamo.seed(MATCHES, sample_match())
    s3.fail_with = code
    assert call("GET", "/api/matches/m-aaaaaaaaaaaa/transcript/red") == (200, [])


@pytest.mark.parametrize("count, expected_first", [(499, 0), (500, 0), (501, 1)])
def test_transcript_line_count_boundary(dynamo, s3, call, count, expected_first):
    dynamo.seed(MATCHES, sample_match())
    lines = [json.dumps({"type": "model", "n": i}) for i in range(count)]
    s3.put_text("matches/m-aaaaaaaaaaaa/red/transcript.jsonl", "\n".join(lines) + "\n")
    status, body = call("GET", "/api/matches/m-aaaaaaaaaaaa/transcript/red")
    assert status == 200
    assert len(body) == min(count, 500)
    assert body[0]["n"] == expected_first and body[-1]["n"] == count - 1


# ------------------------------------------------- hardening: dispatch


def test_dispatch_trailing_slash_is_tolerated(dynamo, call):
    assert call("GET", "/api/health/") == (200, {"ok": True})
    assert call("GET", "/api/tasks/")[0] == 200


def test_dispatch_v1_httpmethod_and_path_fallback(dynamo):
    import handler

    event = {"httpMethod": "GET", "path": "/api/health", "headers": {}}
    resp = handler.lambda_handler(event, None)
    assert resp["statusCode"] == 200 and json.loads(resp["body"]) == {"ok": True}


def test_dispatch_post_on_match_detail_is_method_not_allowed(dynamo, call):
    status, body = call("POST", "/api/matches/m-aaaaaaaaaaaa", {})
    assert status == 404 and "method not allowed" in body["error"]
    status, body = call("POST", "/api/matches/m-aaaaaaaaaaaa/transcript/red", {})
    assert status == 404 and "method not allowed" in body["error"]
    status, body = call("GET", "/api/matches/m-aaaaaaaaaaaa/transcript")
    assert status == 404 and body == {"error": "route not found"}
