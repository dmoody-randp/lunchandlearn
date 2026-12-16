"""KPI / cost math, files_changed, check command, progress throttling and artifact layout."""

from __future__ import annotations

import json

import pytest

from arena_harness.diffing import diff_workspaces
from arena_harness.models import CATALOG, compute_cost_usd
from arena_harness.run_state import Limits, RunState
from tests.conftest import MemoryStorage, make_task, tool_turn


@pytest.mark.parametrize(
    "key,tin,tout,expected",
    [
        ("opus-5-5", 1_000_000, 1_000_000, 90.0),
        ("sonnet-5-5", 81_234, 9_120, round(81_234 * 3 / 1e6 + 9_120 * 15 / 1e6, 6)),
        ("ergo", 0, 0, 0.0),
        ("nova-2-lite", 1_000_000, 0, 0.30),
        ("nova-pro", 0, 1_000_000, 3.20),
        ("haiku-5-5", 500_000, 200_000, 1.5),
        ("not-in-catalog", 10, 10, 0.0),
    ],
)
def test_cost_math(key, tin, tout, expected):
    assert compute_cost_usd(key, tin, tout) == pytest.approx(expected)


def test_catalog_matches_spec_section_4():
    assert set(CATALOG) == {"ergo", "opus-5-5", "sonnet-5-5", "haiku-5-5", "nova-pro", "nova-2-lite"}
    assert CATALOG["opus-5-5"]["bedrock_id"] == "us.anthropic.claude-opus-5-5"
    assert (CATALOG["ergo"]["in"], CATALOG["ergo"]["out"]) == (1.00, 3.00)


def test_kpis_from_scripted_run(run):
    script = [
        {**tool_turn("write_file", path="a.py", content="print(1)\n"), "usage": {"input": 1000, "output": 100}},
        {**tool_turn("read_file", path="nope.txt"), "usage": {"input": 2000, "output": 200}},  # tool error
        {**tool_turn("run_shell", command="echo hi"), "usage": {"input": 3000, "output": 300}},
        {"text": "final words", "usage": {"input": 4000, "output": 400}},
    ]
    result, _ = run(make_task(check_command="python a.py"), script)
    k = result["kpis"]
    assert result["status"] == "finished" and result["final_answer"] == "final words"
    assert (k["turns"], k["tool_calls"], k["tool_errors"]) == (4, 3, 1)
    assert (k["input_tokens"], k["output_tokens"]) == (10_000, 1_000)
    assert k["cost_usd"] == pytest.approx(10_000 * 3 / 1e6 + 1_000 * 15 / 1e6)  # sonnet-5-5 prices
    assert k["files_changed"] == 1
    assert k["check_passed"] is True
    assert k["wall_clock_s"] >= 0


def test_check_command_failure_and_output_truncation(run):
    cmd = "python -c \"print('x' * 10000)\"; exit 1"
    result, _ = run(make_task(check_command=cmd), [{"text": "done"}])
    assert result["kpis"]["check_passed"] is False
    assert len(result["kpis"]["check_output"].encode()) < 4096 + 200
    assert "truncated" in result["kpis"]["check_output"]


def test_check_is_run_inside_workspace_and_sees_agent_changes(run):
    script = [tool_turn("write_file", path="ok.flag", content="1"), {"text": "done"}]
    result, _ = run(make_task(check_command="test -f ok.flag"), script)
    assert result["kpis"]["check_passed"] is True


def test_check_timeout_is_a_failure_not_a_crash(run):
    result, _ = run(make_task(check_command="sleep 30"), [{"text": "done"}], check_timeout_s=1)
    assert result["kpis"]["check_passed"] is False
    assert "timed out" in result["kpis"]["check_output"]
    assert result["status"] == "finished"


def test_no_check_command_gives_null_check_fields(run):
    result, _ = run(make_task(check_command=None), [{"text": "done"}])
    assert result["kpis"]["check_passed"] is None and result["kpis"]["check_output"] is None


def test_workspace_diff_artifact_and_files_changed(run):
    files = {"keep.txt": "same\n", "edit.txt": "old\n", "gone.txt": "bye\n"}
    script = [
        tool_turn("write_file", path="edit.txt", content="new\n"),
        tool_turn("write_file", path="added.txt", content="fresh\n"),
        tool_turn("run_shell", command="rm gone.txt"),
        {"text": "done"},
    ]
    result, storage = run(make_task(), script, workspace_files=files)
    diff = storage.objects["matches/m-abcdef123456/red/workspace.diff"].decode()
    assert result["kpis"]["files_changed"] == 3
    assert "-old" in diff and "+new" in diff and "+fresh" in diff and "-bye" in diff
    assert "keep.txt" not in diff


def test_diff_ignores_caches_and_flags_binary(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    for d in (a, b):
        d.mkdir()
    (b / "__pycache__").mkdir()
    (b / "__pycache__" / "x.pyc").write_bytes(b"\x00\x01")
    (b / "blob.bin").write_bytes(b"\x00\x01\x02")
    text, changed = diff_workspaces(a, b)
    assert changed == 1 and "Binary files" in text and "pycache" not in text


def test_artifact_layout_and_result_schema(run, cfg):
    result, storage = run(make_task(), [tool_turn("list_dir", path="."), {"text": "ok"}])
    base = f"matches/{cfg.match_id}/{cfg.side}/"
    assert {base + n for n in ("result.json", "transcript.jsonl", "workspace.diff", "progress.json")} <= set(
        storage.objects
    )
    stored = storage.json(base + "result.json")
    assert stored == result
    assert set(stored) == {
        "match_id",
        "side",
        "model_key",
        "bedrock_id",
        "status",
        "final_answer",
        "error",
        "kpis",
        "started_at",
        "finished_at",
    }
    assert set(stored["kpis"]) == {
        "turns",
        "tool_calls",
        "tool_errors",
        "input_tokens",
        "output_tokens",
        "cost_usd",
        "wall_clock_s",
        "check_passed",
        "check_output",
        "files_changed",
    }
    assert storage.puts[-1].endswith("result.json")  # written last, after the other artifacts
    events = [json.loads(line) for line in storage.objects[base + "transcript.jsonl"].decode().splitlines()]
    assert [e["type"] for e in events] == ["model", "tool_call", "tool_result", "model"]
    assert all("t" in e for e in events)
    progress = storage.json(base + "progress.json")
    assert set(progress) == {
        "phase",
        "started_at",
        "turns",
        "tool_calls",
        "tokens",
        "last_action",
        "updated_at",
    }
    assert progress["turns"] == 2 and progress["tool_calls"] == 1


def test_progress_is_throttled_to_every_3_seconds():
    now = [100.0]
    storage = MemoryStorage()
    state = RunState(
        match_id="m",
        side="blue",
        model_key="ergo",
        limits=Limits(),
        storage=storage,
        prefix="matches/m/blue/",
        clock=lambda: now[0],
    )
    progress_puts = lambda: storage.puts.count("matches/m/blue/progress.json")  # noqa: E731
    assert state.maybe_flush() is True and progress_puts() == 1
    for _ in range(10):  # a burst of events within the window does not rewrite progress
        state.event("model", text="x")
    now[0] += 2.9
    assert state.maybe_flush() is False and progress_puts() == 1
    now[0] += 0.2
    assert state.maybe_flush() is True and progress_puts() == 2
    assert storage.objects["matches/m/blue/transcript.jsonl"].count(b"\n") == 10
    assert state.maybe_flush(force=True) is True and progress_puts() == 3
