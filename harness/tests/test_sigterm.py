"""SIGTERM handling: end-to-end (real subprocess) plus registry race / staleness tests for sandbox.py."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from arena_harness import sandbox
from arena_harness.sandbox import (
    ToolError,
    begin_shutdown,
    kill_active_processes,
    reset_shutdown,
    run_subprocess,
)

HARNESS_DIR = Path(__file__).resolve().parent.parent
SLEEP_MARK = "60.314159"  # unique argument so we can find (only) our own sleep process


@pytest.fixture(autouse=True)
def _clean_registry():
    reset_shutdown()
    yield
    reset_shutdown()
    kill_active_processes()
    sandbox._ACTIVE_PROCS.clear()
    sandbox._ACTIVE_PGIDS.clear()


def _find_pids(marker: str) -> list[int]:
    """PIDs of live (non-zombie) processes whose cmdline contains ``marker`` (Linux /proc scan)."""
    pids = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        try:
            cmdline = (entry / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
            state = (entry / "stat").read_text().rsplit(")", 1)[1].split()[0]
        except (OSError, IndexError):
            continue
        if marker in cmdline and state != "Z":
            pids.append(int(entry.name))
    return pids


def _wait_for(predicate, timeout: float, interval: float = 0.05) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


# ---------------------------------------------------------------- end-to-end ------------------------------------


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="uses /proc to look for surviving processes")
def test_sigterm_during_run_shell_exits_0_with_error_result_and_leaves_no_process(tmp_path):
    task_file = tmp_path / "task.json"
    task_file.write_text(
        json.dumps(
            {
                "task_id": "t-sigterm",
                "prompt": "sleep",
                "tools": ["shell"],
                "limits": {"max_turns": 10, "timeout_s": 120, "max_tokens": 50000},
            }
        )
    )
    script = tmp_path / "script.json"
    script.write_text(
        json.dumps(
            [
                {
                    "text": "sleeping",
                    "tool_calls": [{"name": "run_shell", "input": {"command": f"sleep {SLEEP_MARK}"}}],
                },
                {"text": "should never get here"},
            ]
        )
    )
    out = tmp_path / "out"
    base = out / "matches" / "m-000000000009" / "red"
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
            "--match-id",
            "m-000000000009",
        ],
        cwd=HARNESS_DIR,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert _wait_for(lambda: (base / "progress.json").exists(), 30), "progress.json never appeared"
        assert _wait_for(lambda: bool(_find_pids(f"sleep {SLEEP_MARK}")), 30), "the tool's sleep never started"
        sent = time.monotonic()
        proc.send_signal(signal.SIGTERM)
        stdout, stderr = proc.communicate(timeout=25)
        elapsed = time.monotonic() - sent
        assert proc.returncode == 0, stderr
        assert elapsed < 25, f"shutdown took {elapsed:.1f}s"
        assert json.loads(stdout)["status"] == "error"
        result = json.loads((base / "result.json").read_text())
        assert result["status"] == "error"
        assert "Terminated" in (result.get("error") or "")
        assert _wait_for(lambda: not _find_pids(f"sleep {SLEEP_MARK}"), 5), "sleep process survived SIGTERM"
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        for pid in _find_pids(f"sleep {SLEEP_MARK}"):
            try:
                os.killpg(os.getpgid(pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass


# ---------------------------------------------------------------- registry / races ------------------------------


def test_registry_is_empty_after_worker_joins_and_late_kill_is_harmless(tmp_path):
    outcome = {}

    def worker():
        outcome["result"] = run_subprocess(["bash", "-c", "sleep 30"], tmp_path, timeout=60)

    t = threading.Thread(target=worker)
    t.start()
    try:
        assert _wait_for(lambda: bool(sandbox._ACTIVE_PGIDS), 5)
        pgids = set(sandbox._ACTIVE_PGIDS)
        kill_active_processes()
        t.join(timeout=10)
        assert not t.is_alive()
    finally:
        for pgid in list(sandbox._ACTIVE_PGIDS) or []:
            sandbox._kill_group(pgid)
        t.join(timeout=10)
    assert outcome["result"][0] != 0
    assert sandbox._ACTIVE_PGIDS == set() and sandbox._ACTIVE_PROCS == {}
    # the group is gone and the registry is empty: killing again must not raise (nor touch anything)
    kill_active_processes()
    for pgid in pgids:
        sandbox._kill_group(pgid)  # ProcessLookupError swallowed


def test_registry_cleared_after_normal_exit_timeout_and_exception(tmp_path):
    assert run_subprocess(["bash", "-c", "exit 3"], tmp_path, timeout=10)[0] == 3
    assert sandbox._ACTIVE_PGIDS == set()
    with pytest.raises(ToolError, match="timed out"):
        run_subprocess(["bash", "-c", "sleep 30"], tmp_path, timeout=0.3)
    assert sandbox._ACTIVE_PGIDS == set()
    with pytest.raises(FileNotFoundError):
        run_subprocess(["/nonexistent-binary-xyz"], tmp_path, timeout=5)
    assert sandbox._ACTIVE_PGIDS == set()
    kill_active_processes()


def test_kill_active_processes_tolerates_lookup_and_permission_errors(tmp_path, monkeypatch):
    class FakeProc:
        returncode = None

    sandbox._ACTIVE_PROCS.update({111111: FakeProc(), 222222: FakeProc()})
    seen = []

    def fake_killpg(pgid, sig):
        seen.append(pgid)
        raise ProcessLookupError if pgid == 111111 else PermissionError

    monkeypatch.setattr(sandbox.os, "killpg", fake_killpg)
    kill_active_processes()  # must not raise, and must still try every group
    assert sorted(seen) == [111111, 222222]


def test_kill_skips_groups_whose_leader_was_already_reaped(monkeypatch):
    """A stale entry (leader reaped, pgid possibly recycled) must never be signalled."""

    class Reaped:
        returncode = 0

    sandbox._ACTIVE_PROCS[424242] = Reaped()
    called = []
    monkeypatch.setattr(sandbox.os, "killpg", lambda pgid, sig: called.append(pgid))
    kill_active_processes()
    assert called == []


def test_sigterm_during_spawn_kills_the_new_group(tmp_path, monkeypatch):
    """Shutdown begins while Popen is in flight: the freshly spawned group must be killed, not left running."""
    real_popen = subprocess.Popen
    spawned = {}

    def popen_then_sigterm(*args, **kwargs):
        proc = real_popen(*args, **kwargs)
        spawned["proc"] = proc
        # The SIGTERM handler runs on another thread here: it blocks on the lock held by the spawner until the
        # group is registered, exactly like a signal landing between Popen() and registration.
        spawned["handler"] = threading.Thread(target=begin_shutdown)
        spawned["handler"].start()
        time.sleep(0.2)
        return proc

    monkeypatch.setattr(sandbox.subprocess, "Popen", popen_then_sigterm)
    start = time.monotonic()
    code, _ = run_subprocess(["bash", "-c", "sleep 30"], tmp_path, timeout=60)
    spawned["handler"].join(timeout=5)
    assert code != 0 and time.monotonic() - start < 10  # SIGKILLed immediately, not after 30 s
    assert spawned["proc"].returncode is not None
    assert sandbox._ACTIVE_PGIDS == set()


def test_shutdown_flag_set_during_spawn_kills_group_without_handler_thread(tmp_path, monkeypatch):
    """Flag raised between Popen and registration (same thread): the post-registration re-check kills the group."""
    real_popen = subprocess.Popen
    spawned = {}

    def popen_then_flag(*args, **kwargs):
        proc = real_popen(*args, **kwargs)
        spawned["proc"] = proc
        sandbox._SHUTTING_DOWN.set()
        return proc

    monkeypatch.setattr(sandbox.subprocess, "Popen", popen_then_flag)
    code, _ = run_subprocess(["bash", "-c", "sleep 30"], tmp_path, timeout=60)
    assert code == -signal.SIGKILL
    assert sandbox._ACTIVE_PGIDS == set()


def test_no_new_process_after_shutdown_began(tmp_path):
    begin_shutdown()
    marker = tmp_path / "ran"
    with pytest.raises(ToolError, match="shutting down"):
        run_subprocess(["bash", "-c", f"touch {marker}"], tmp_path, timeout=5)
    assert not marker.exists()
    assert sandbox._ACTIVE_PGIDS == set()


def test_interrupted_run_subprocess_kills_its_group(tmp_path, monkeypatch):
    """An exception escaping communicate() (e.g. SystemExit from a signal handler) must not orphan the group."""
    real_popen = subprocess.Popen
    spawned = {}

    def tracking_popen(*args, **kwargs):
        spawned["proc"] = real_popen(*args, **kwargs)
        return spawned["proc"]

    def boom(self, *a, **k):
        raise SystemExit("terminated")

    monkeypatch.setattr(sandbox.subprocess, "Popen", tracking_popen)
    monkeypatch.setattr(real_popen, "communicate", boom)
    try:
        with pytest.raises(SystemExit):
            run_subprocess(["bash", "-c", "sleep 30"], tmp_path, timeout=60)
    finally:
        monkeypatch.undo()
    proc = spawned["proc"]
    assert proc.wait(timeout=5) == -signal.SIGKILL
    assert sandbox._ACTIVE_PGIDS == set()
