"""Regression tests for the hardening pass: limits clamping, zip guards, subprocess hangs, progress, CLI edges."""

from __future__ import annotations

import asyncio
import io
import json
import os
import signal
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

import pytest

from arena_harness import cli, diffing, runner, sandbox, task_io
from arena_harness.diffing import MAX_DIFF_BYTES, diff_workspaces
from arena_harness.run_state import TRANSCRIPT_FIELD_LIMIT, Limits, _clip
from arena_harness.sandbox import MAX_WRITE_BYTES, Sandbox, ToolError, run_subprocess
from arena_harness.task_io import ConfigError, normalize_task, safe_extract_zip
from tests.conftest import make_task, tool_turn

HARNESS_DIR = Path(__file__).resolve().parents[1]
RESULT_KEY = "matches/m-abcdef123456/red/result.json"
PROGRESS_KEY = "matches/m-abcdef123456/red/progress.json"


def make_zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


# ---- Limits -----------------------------------------------------------------------------------------------


def test_limits_none_and_partial_overrides_use_defaults():
    assert Limits.from_task(None) == Limits()
    assert Limits.from_task({}) == Limits()
    assert Limits.from_task({"max_turns": 5}).timeout_s == 900
    assert Limits.from_task({"max_turns": 5}) == Limits(max_turns=5)


def test_limits_oversized_values_are_clamped_to_api_maxima():
    # mirrors LIMIT_BOUNDS in backend/api/handler.py
    limits = Limits.from_task({"max_turns": 10**9, "timeout_s": 10**9, "max_tokens": 10**12})
    assert limits == Limits(max_turns=200, timeout_s=3600, max_tokens=2_000_000)
    assert Limits.from_task({"max_turns": 200}).max_turns == 200  # the maximum itself is allowed
    assert Limits.from_task({"max_turns": 1}).max_turns == 1


@pytest.mark.parametrize("bad", [0, -1, -10_000, "0", "-3"])
def test_limits_non_positive_fall_back_to_default(bad):
    assert Limits.from_task({"max_turns": bad, "timeout_s": bad, "max_tokens": bad}) == Limits()


@pytest.mark.parametrize("bad", [None, True, "abc", [], {}, float("inf"), float("nan")])
def test_limits_null_and_garbage_fall_back_to_default(bad):
    assert Limits.from_task({"max_turns": bad, "timeout_s": bad, "max_tokens": bad}) == Limits()


def test_limits_non_dict_raw_and_mixed_inputs():
    assert Limits.from_task(["max_turns"]) == Limits()
    mixed = Limits.from_task({"max_turns": -5, "timeout_s": 10**7, "max_tokens": 1234})
    assert mixed == Limits(max_turns=40, timeout_s=3600, max_tokens=1234)


# ---- zip extraction ---------------------------------------------------------------------------------------


def test_zip_absolute_path_entry_rejected(tmp_path):
    with pytest.raises(ConfigError, match="unsafe"):
        safe_extract_zip(make_zip({"/tmp/abs-evil.txt": "x"}), tmp_path / "ws")
    assert not Path("/tmp/abs-evil.txt").exists()


def test_zip_declared_size_too_large_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(task_io, "MAX_UNZIPPED_BYTES", 100)
    with pytest.raises(ConfigError, match="too large"):
        safe_extract_zip(make_zip({"a.txt": "x" * 200}), tmp_path / "ws")


def test_zip_understated_sizes_are_counted_by_actual_decompressed_bytes(tmp_path, monkeypatch):
    """Headers declare 10 bytes per file (passes the declared-size check) but the streams deliver 60 each."""
    data = make_zip({"a.txt": "0123456789", "b.txt": "0123456789"})  # built before ZipFile.open is patched
    monkeypatch.setattr(task_io, "MAX_UNZIPPED_BYTES", 100)
    monkeypatch.setattr(zipfile.ZipFile, "open", lambda self, info, *a, **k: io.BytesIO(b"x" * 60))
    with pytest.raises(ConfigError, match="too large"):
        safe_extract_zip(data, tmp_path / "ws")


def test_zip_within_limit_still_extracts(tmp_path, monkeypatch):
    monkeypatch.setattr(task_io, "MAX_UNZIPPED_BYTES", 100)
    assert safe_extract_zip(make_zip({"a.txt": "x" * 50, "d/b.txt": "y" * 50}), tmp_path / "ws") == 2
    assert (tmp_path / "ws" / "d" / "b.txt").read_text() == "y" * 50


# ---- sandbox ----------------------------------------------------------------------------------------------


def test_setsid_escaped_descendant_cannot_hang_the_runner(tmp_path):
    start = time.monotonic()
    with pytest.raises(ToolError, match="timed out") as excinfo:
        run_subprocess(["bash", "-c", "setsid sleep 100 & echo started"], tmp_path, timeout=2)
    assert time.monotonic() - start < 2 + sandbox.POST_KILL_DRAIN_S + 3
    assert "started" in str(excinfo.value)  # partial output survives


def test_zero_or_negative_budget_is_an_immediate_timeout(tmp_path):
    sb = Sandbox(tmp_path, deadline_fn=lambda: 0.0)
    with pytest.raises(ToolError, match="timed out"):
        sb.run_shell("touch should-not-exist")
    assert not (tmp_path / "should-not-exist").exists()
    with pytest.raises(ToolError, match="timed out"):
        Sandbox(tmp_path, deadline_fn=lambda: -5.0).run_python("open('nope','w')")
    assert not (tmp_path / "nope").exists()
    with pytest.raises(ToolError, match="timed out"):
        run_subprocess(["true"], tmp_path, timeout=0)


def test_small_positive_budget_is_not_rounded_up_to_a_second(tmp_path):
    start = time.monotonic()
    with pytest.raises(ToolError, match="timed out"):
        Sandbox(tmp_path, deadline_fn=lambda: 0.2).run_shell("sleep 30")
    assert time.monotonic() - start < 3


def test_write_file_size_cap(tmp_path):
    sb = Sandbox(tmp_path)
    assert "wrote" in sb.write_file("ok.txt", "a" * MAX_WRITE_BYTES)
    with pytest.raises(ToolError, match="too large"):
        sb.write_file("big.txt", "a" * (MAX_WRITE_BYTES + 1))
    assert not (tmp_path / "big.txt").exists()


# ---- transcript clipping / diff ---------------------------------------------------------------------------


def test_clip_truncates_long_strings_recursively():
    huge = "x" * (TRANSCRIPT_FIELD_LIMIT * 3)
    clipped = _clip({"a": huge, "n": 7, "none": None, "nested": [huge, {"deep": [huge, 1.5]}], "short": "ok"})
    assert "truncated" in clipped["a"] and len(clipped["a"]) < TRANSCRIPT_FIELD_LIMIT + 100
    assert clipped["n"] == 7 and clipped["none"] is None and clipped["short"] == "ok"
    assert "truncated" in clipped["nested"][0]
    assert "truncated" in clipped["nested"][1]["deep"][0] and clipped["nested"][1]["deep"][1] == 1.5


def test_event_clips_fields_in_the_transcript(cfg):
    from arena_harness.run_state import RunState
    from tests.conftest import MemoryStorage

    state = RunState(match_id="m", side="red", model_key="ergo", limits=Limits(), storage=MemoryStorage(), prefix="p/")
    state.event(
        "tool_result", output="y" * (TRANSCRIPT_FIELD_LIMIT * 2), extra={"k": ["z" * TRANSCRIPT_FIELD_LIMIT * 2]}
    )
    event = state.transcript[0]
    assert "truncated" in event["output"] and "truncated" in event["extra"]["k"][0]


def test_diff_is_truncated_at_the_cap(tmp_path):
    before, after = tmp_path / "before", tmp_path / "after"
    before.mkdir()
    after.mkdir()
    (after / "big.txt").write_text("line of text\n" * 100_000)  # ~1.3 MB, all additions
    text, changed = diff_workspaces(before, after)
    assert changed == 1
    assert text.endswith("... [diff truncated]\n")
    assert len(text.encode()) <= MAX_DIFF_BYTES + len("\n... [diff truncated]\n")


def test_diff_small_change_is_not_truncated(tmp_path):
    before, after = tmp_path / "before", tmp_path / "after"
    before.mkdir()
    after.mkdir()
    (after / "a.txt").write_text("hi\n")
    text, _ = diff_workspaces(before, after)
    assert "diff truncated" not in text and "+hi" in text


def test_diff_marks_missing_trailing_newline(tmp_path):
    before, after = tmp_path / "before", tmp_path / "after"
    before.mkdir()
    after.mkdir()
    (before / "a.txt").write_text("one\n")
    (after / "a.txt").write_text("one\ntwo")
    text, changed = diff_workspaces(before, after)
    assert changed == 1
    assert "+two\n\\ No newline at end of file\n" in text


def test_diff_binary_files_are_reported_not_diffed(tmp_path):
    before, after = tmp_path / "before", tmp_path / "after"
    before.mkdir()
    after.mkdir()
    (after / "blob.bin").write_bytes(b"\x00\x01\x02")
    text, changed = diffing.diff_workspaces(before, after)
    assert changed == 1 and "Binary files" in text


# ---- runner: never-raises branches, progress, final answer, watchdog -----------------------------------------


def test_diff_failure_is_recorded_and_result_still_written(run, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("diff exploded")

    monkeypatch.setattr(runner, "diff_workspaces", boom)
    result, storage = run(script=[{"text": "done"}])
    assert result["status"] == "finished"
    assert b"# diff failed: RuntimeError: diff exploded" in storage.objects["matches/m-abcdef123456/red/workspace.diff"]
    assert RESULT_KEY in storage.objects


def test_check_that_cannot_run_is_recorded_as_failed(run, monkeypatch):
    def boom(self, *a, **k):
        raise OSError("no bash")

    monkeypatch.setattr(Sandbox, "run_check", boom)
    result, storage = run(make_task(check_command="true"), [{"text": "done"}])
    assert result["status"] == "finished"
    assert result["kpis"]["check_passed"] is False
    assert "check could not run: no bash" in result["kpis"]["check_output"]
    assert RESULT_KEY in storage.objects


def test_check_timeout_is_reported_as_failure(run):
    result, _ = run(make_task(check_command="sleep 30"), [{"text": "done"}], check_timeout_s=1)
    assert result["kpis"]["check_passed"] is False
    assert "timed out" in result["kpis"]["check_output"]


def test_progress_last_action_reflects_final_status(run):
    _, storage = run(script=[{"text": "done"}])
    assert storage.json(PROGRESS_KEY)["last_action"] == "finished"

    task = make_task(limits={"max_turns": 2, "timeout_s": 30, "max_tokens": 1_000_000})
    result, storage = run(task, [tool_turn("list_dir", path=".") for _ in range(5)])
    assert result["status"] == "turn_limit"
    assert storage.json(PROGRESS_KEY)["last_action"] == "stopped: turn_limit"

    result, storage = run(script=[{"raise": "boom"}])
    assert result["status"] == "error"
    assert storage.json(PROGRESS_KEY)["last_action"] == "stopped: error"


def test_final_answer_comes_only_from_a_tool_free_turn(run):
    script = [
        {"text": "thinking out loud", "tool_calls": [{"name": "list_dir", "input": {"path": "."}}]},
        {"text": "the real answer"},
    ]
    result, _ = run(script=script)
    assert result["final_answer"] == "the real answer"


def test_final_answer_never_comes_from_a_tool_turn_when_a_limit_stops_the_run(run):
    task = make_task(limits={"max_turns": 1, "timeout_s": 30, "max_tokens": 1_000_000})
    script = [{"text": "plan: not an answer", "tool_calls": [{"name": "list_dir", "input": {"path": "."}}]}]
    result, _ = run(task, script)
    assert result["status"] == "turn_limit"
    assert "plan: not an answer" not in result["final_answer"]  # (the cancelled call's stop notice is not a tool turn)


def test_final_answer_cleared_when_terminal_turn_has_no_text(run):
    from arena_harness.hooks import ArenaHooks
    from arena_harness.run_state import RunState
    from tests.conftest import MemoryStorage

    state = RunState(match_id="m", side="red", model_key="ergo", limits=Limits(), storage=MemoryStorage(), prefix="p/")
    state.final_answer = "stale"
    hooks = ArenaHooks(state)

    class Resp:
        message = {"role": "assistant", "content": [{"text": "   "}]}

    class Event:
        exception = None
        stop_response = Resp()

    hooks.after_model(Event())
    assert state.final_answer == ""


def test_max_tokens_stop_reason_is_an_error_with_the_reason(run):
    result, _ = run(script=[{"text": "cut off mid-sent", "stop_reason": "max_tokens"}])
    assert result["status"] == "error"
    assert "MaxTokensReachedException" in result["error"] and "maximum token limit" in result["error"]


def test_timeout_clock_is_shared_with_the_limit_checks(run, monkeypatch):
    """Time spent preparing the workspace counts against timeout_s for the watchdog and the asyncio backstop."""
    intervals: list[float] = []
    waits: list[float] = []
    real_timer, real_wait_for = threading.Timer, asyncio.wait_for

    def timer(interval, fn, *a, **k):
        intervals.append(interval)
        return real_timer(interval, fn, *a, **k)

    async def wait_for(aw, timeout):
        waits.append(timeout)
        return await real_wait_for(aw, timeout)

    monkeypatch.setattr(runner.threading, "Timer", timer)
    monkeypatch.setattr(runner.asyncio, "wait_for", wait_for)
    monkeypatch.setattr(runner, "TIMEOUT_GRACE_S", 0.0)

    def slow_prepare(_task):
        time.sleep(1.0)

    task = make_task(limits={"max_turns": 5, "timeout_s": 5, "max_tokens": 1_000_000})
    result, _ = run(task, [{"text": "ok"}], prepare_workspace=slow_prepare)
    assert result["status"] == "finished"
    assert intervals and intervals[0] < 4.5
    assert waits and waits[0] < 4.5


def test_expired_budget_before_the_agent_starts_is_a_timeout(run):
    def slow_prepare(_task):
        time.sleep(1.2)

    task = make_task(limits={"max_turns": 5, "timeout_s": 1, "max_tokens": 1_000_000})
    result, _ = run(task, [{"text": "never"}], prepare_workspace=slow_prepare)
    assert result["status"] == "timeout"


# ---- task normalisation -----------------------------------------------------------------------------------


def test_normalize_task_requires_a_prompt():
    with pytest.raises(ConfigError, match="no prompt"):
        normalize_task({"task_id": "t"})
    with pytest.raises(ConfigError, match="no prompt"):
        normalize_task({"prompt": ""})


def test_normalize_task_tools_defaults_and_validation():
    assert normalize_task({"prompt": "p"})["tools"] == ["files", "shell", "python"]
    assert normalize_task({"prompt": "p", "tools": ["files"]})["tools"] == ["files"]
    assert normalize_task({"prompt": "p", "tools": []})["tools"] == []
    for bad in ("files", ("files",), {"files": 1}, 7, ["files", "nope"], ["files", 3], [["files"]]):
        with pytest.raises(ConfigError, match="tools"):
            normalize_task({"prompt": "p", "tools": bad})


def test_invalid_tools_are_recorded_as_a_run_error(run):
    result, storage = run(load_task=lambda: normalize_task({"prompt": "p", "tools": "shell"}))
    assert result["status"] == "error" and "tools" in result["error"]
    assert RESULT_KEY in storage.objects


# ---- cli ---------------------------------------------------------------------------------------------------


def test_cli_main_returns_1_with_a_neutral_message_when_run_local_raises(tmp_path, monkeypatch, capsys):
    def boom(args):
        raise OSError("disk on fire")

    monkeypatch.setattr(cli, "run_local", boom)
    rc = cli.main(["--local", "--task-file", str(tmp_path / "t.json"), "--out-dir", str(tmp_path / "o")])
    assert rc == 1
    err = capsys.readouterr().err
    assert "fatal: OSError: disk on fire" in err and "could not write" not in err


def test_cli_main_returns_2_for_config_errors(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "run_local", lambda args: (_ for _ in ()).throw(ConfigError("bad")))
    assert cli.main(["--local", "--out-dir", str(tmp_path / "o")]) == 2
    assert "configuration error: bad" in capsys.readouterr().err


def test_bedrock_model_factory_builds_model_with_catalog_id_and_output_cap(monkeypatch, tmp_path):
    from arena_harness.task_io import Config

    monkeypatch.setenv("AWS_REGION", "us-west-2")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIADUMMY")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "dummy")
    cfg = Config(
        "m", "red", "nova-2-lite", "us.amazon.nova-2-lite-v1:0", "t", "b", "tbl", region="us-west-2", workspace=tmp_path
    )
    model = cli.bedrock_model_factory(cfg, {})
    config = model.get_config()
    assert config["model_id"] == "us.amazon.nova-2-lite-v1:0"
    assert config["max_tokens"] == runner.MAX_OUTPUT_TOKENS_PER_RESPONSE == 8192


def _local_args(tmp_path, *extra):
    task_file = tmp_path / "task.json"
    task_file.write_text(json.dumps({"task_id": "t-1", "prompt": "hello", "tools": ["files"]}))
    return ["--local", "--task-file", str(task_file), "--out-dir", str(tmp_path / "out"), "--stub-model", *extra]


def test_workspace_src_seeds_the_workspace_and_is_part_of_the_baseline(tmp_path):
    src = tmp_path / "src"
    (src / "pkg").mkdir(parents=True)
    (src / "pkg" / "seed.txt").write_text("seeded\n")
    assert cli.main(_local_args(tmp_path, "--workspace-src", str(src))) == 0
    workspace = tmp_path / "out" / "workspace"
    assert (workspace / "pkg" / "seed.txt").read_text() == "seeded\n"
    result = json.loads((tmp_path / "out/matches/m-local/red/result.json").read_text())
    assert result["kpis"]["files_changed"] == 1  # only STUB_NOTE.txt; seed.txt is in the snapshot baseline


def test_local_rerun_clears_the_workspace_first(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "seed.txt").write_text("seeded\n")
    args = _local_args(tmp_path, "--workspace-src", str(src))
    assert cli.main(args) == 0
    workspace = tmp_path / "out" / "workspace"
    (workspace / "leftover.txt").write_text("from the previous run")
    assert cli.main(args) == 0
    assert not (workspace / "leftover.txt").exists()
    assert (workspace / "seed.txt").exists()
    result = json.loads((tmp_path / "out/matches/m-local/red/result.json").read_text())
    assert result["kpis"]["files_changed"] == 1  # STUB_NOTE.txt again, not 2 (leftover would be in the baseline)


def test_local_default_workspace_is_cleared_without_a_seed(tmp_path):
    assert cli.main(_local_args(tmp_path)) == 0
    workspace = tmp_path / "out" / "workspace"
    assert (workspace / "STUB_NOTE.txt").exists()
    assert cli.main(_local_args(tmp_path)) == 0
    result = json.loads((tmp_path / "out/matches/m-local/red/result.json").read_text())
    assert result["kpis"]["files_changed"] == 1


def test_explicit_workspace_dir_without_a_seed_is_used_as_is(tmp_path):
    workspace = tmp_path / "mine"
    workspace.mkdir()
    (workspace / "keep.txt").write_text("precious")
    assert cli.main(_local_args(tmp_path, "--workspace-dir", str(workspace))) == 0
    assert (workspace / "keep.txt").read_text() == "precious"


def test_local_workspace_clear_refuses_dangerous_targets(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    src = tmp_path / "s"
    src.mkdir()
    assert cli.main(_local_args(tmp_path, "--workspace-dir", str(tmp_path), "--workspace-src", str(src))) == 0
    result = json.loads((tmp_path / "out/matches/m-local/red/result.json").read_text())
    assert result["status"] == "error" and "refusing to clear" in result["error"]
    assert (tmp_path / "task.json").exists() and src.exists()
    with pytest.raises(ConfigError, match="refusing"):
        cli._clear_workspace(Path("/"))
    with pytest.raises(ConfigError, match="refusing"):
        cli._clear_workspace(tmp_path)


def test_workspace_src_equal_to_workspace_is_rejected(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.txt").write_text("keep")
    assert cli.main(_local_args(tmp_path, "--workspace-dir", str(ws), "--workspace-src", str(ws))) == 0
    assert (ws / "a.txt").read_text() == "keep"
    result = json.loads((tmp_path / "out/matches/m-local/red/result.json").read_text())
    assert result["status"] == "error" and "must not be the workspace" in result["error"]


@pytest.mark.skipif(not hasattr(signal, "SIGTERM") or os.name != "posix", reason="POSIX signals only")
def test_real_sigterm_still_writes_an_error_result_and_exits_0(tmp_path):
    task_file = tmp_path / "task.json"
    task_file.write_text(
        json.dumps({"task_id": "t-term", "prompt": "hi", "tools": ["files"], "limits": {"timeout_s": 120}})
    )
    script = tmp_path / "script.json"
    script.write_text(json.dumps([{"text": "never arrives", "delay_s": 30}]))
    out = tmp_path / "out"
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "arena_harness",
            "--local",
            "--task-file",
            str(task_file),
            "--out-dir",
            str(out),
            "--stub-model",
            str(script),
        ],
        cwd=HARNESS_DIR,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        base = out / "matches" / "m-local" / "red"
        deadline = time.monotonic() + 60
        while not (base / "progress.json").exists():  # written after the SIGTERM handler is installed
            assert proc.poll() is None and time.monotonic() < deadline, proc.communicate()
            time.sleep(0.1)
        time.sleep(1.0)
        proc.send_signal(signal.SIGTERM)
        stdout, stderr = proc.communicate(timeout=60)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 0, stderr
    result = json.loads((base / "result.json").read_text())
    assert result["status"] == "error" and "terminated" in result["error"]
    assert json.loads(stdout)["status"] == "error"
