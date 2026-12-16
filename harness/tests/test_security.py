"""Credential isolation: the agent's shell and the task's check_command must not reach the harness's credentials."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from arena_harness.hardening import harden_process
from arena_harness.sandbox import Sandbox, scrubbed_env

HARNESS_DIR = Path(__file__).resolve().parents[1]
SENTINEL = "SENTINEL-credential-9f3a1c"

linux_non_root_only = pytest.mark.skipif(
    not sys.platform.startswith("linux") or os.geteuid() == 0,
    reason="/proc/<pid>/environ protection is Linux-only and root bypasses it",
)

CREDENTIAL_ENV = {
    "AWS_SECRET_ACCESS_KEY": SENTINEL,
    "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI": f"/v2/credentials/{SENTINEL}",
    "AWS_CONTAINER_AUTHORIZATION_TOKEN": SENTINEL,
}


def _clean_env(**extra: str) -> dict[str, str]:
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), **CREDENTIAL_ENV, **extra}


def _harness_child(body: str, *, harden: bool) -> str:
    """Run ``body`` in a fresh python 'harness' that holds credential sentinels in its environment."""
    code = textwrap.dedent(
        f"""
        import os, tempfile
        from pathlib import Path
        from arena_harness.hardening import harden_process
        from arena_harness.sandbox import Sandbox
        if {harden!r}:
            assert harden_process()
        sb = Sandbox(tempfile.mkdtemp())
        pid = os.getpid()
        """
    ) + textwrap.dedent(body)
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=HARNESS_DIR,
        env=_clean_env(),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


@linux_non_root_only
def test_unhardened_child_can_read_parent_environ_control():
    """Control: without prctl the same-uid child shell *can* read the harness environ (proves the test is sensitive)."""
    out = _harness_child("print(sb.run_shell(f'cat /proc/{pid}/environ'))", harden=False)
    assert SENTINEL in out


@linux_non_root_only
def test_run_shell_child_cannot_read_harness_environ_after_prctl():
    out = _harness_child(
        """
        print(sb.run_shell(f'cat /proc/{pid}/environ; echo rc=$?'))
        print(sb.run_shell('env'))
        """,
        harden=True,
    )
    assert SENTINEL not in out
    assert "Permission denied" in out and "AWS_" not in out


@linux_non_root_only
def test_run_python_child_cannot_open_harness_mem_or_environ_after_prctl():
    out = _harness_child(
        """
        code = (
            "import sys\\n"
            f"for name in ('environ', 'mem'):\\n"
            f"    try:\\n"
            f"        open('/proc/{pid}/' + name, 'rb').read(1)\\n"
            f"        print(name, 'READABLE')\\n"
            f"    except OSError as e:\\n"
            f"        print(name, 'denied', type(e).__name__)\\n"
        )
        print(sb.run_python(code))
        """,
        harden=True,
    )
    assert "READABLE" not in out
    assert "environ denied" in out and "mem denied" in out


def test_harden_process_is_a_noop_off_linux(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    assert harden_process() is False


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="prctl is Linux-only")
def test_harden_process_clears_dumpable_flag_in_a_fresh_process():
    code = (
        "from arena_harness.hardening import harden_process;"
        "import ctypes;"
        "assert harden_process();"
        "print(ctypes.CDLL(None).prctl(3, 0, 0, 0, 0))"  # PR_GET_DUMPABLE
    )
    proc = subprocess.run(
        [sys.executable, "-c", code], cwd=HARNESS_DIR, capture_output=True, text=True, timeout=60, check=False
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "0"


def test_scrubbed_env_never_carries_aws_vars_even_if_requested(monkeypatch):
    for k, v in CREDENTIAL_ENV.items():
        monkeypatch.setenv(k, v)
    env = scrubbed_env({"AWS_SESSION_TOKEN": SENTINEL, "ECS_CONTAINER_METADATA_URI": SENTINEL, "FOO": "bar"})
    assert env["FOO"] == "bar"
    assert not [k for k in env if k.startswith(("AWS_", "ECS_"))]
    assert SENTINEL not in json.dumps(env)


def test_run_check_uses_scrubbed_env(tmp_path, monkeypatch):
    for k, v in CREDENTIAL_ENV.items():
        monkeypatch.setenv(k, v)
    passed, out = Sandbox(tmp_path).run_check('env; test -z "$AWS_SECRET_ACCESS_KEY"')
    assert passed is True
    assert SENTINEL not in out and "AWS_" not in out


@linux_non_root_only
def test_check_command_cannot_reach_credentials_end_to_end(tmp_path):
    """Full `python -m arena_harness --local`: check_command prints its env and tries to read the harness environ."""
    task = {
        "task_id": "t-sec",
        "prompt": "noop",
        "tools": ["shell"],
        "check_command": "env; echo ---; cat /proc/$PPID/environ; echo rc=$?; test -r /proc/$PPID/mem && echo MEM-OK",
        "limits": {"max_turns": 5, "timeout_s": 60, "max_tokens": 50000},
    }
    task_file = tmp_path / "task.json"
    task_file.write_text(json.dumps(task))
    script = tmp_path / "script.json"
    script.write_text(
        json.dumps(
            [
                {"tool_calls": [{"name": "run_shell", "input": {"command": "env; cat /proc/$PPID/environ; echo end"}}]},
                {"text": "done"},
            ]
        )
    )
    out = tmp_path / "out"
    proc = subprocess.run(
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
        env=_clean_env(),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    base = out / "matches" / "m-local" / "red"
    result = json.loads((base / "result.json").read_text())
    check_output = result["kpis"]["check_output"]
    assert "Permission denied" in check_output and "MEM-OK" not in check_output
    assert SENTINEL not in check_output
    transcript = (base / "transcript.jsonl").read_text()
    assert "Permission denied" in transcript  # the agent's own run_shell was blocked too
    assert SENTINEL not in transcript and SENTINEL not in (base / "result.json").read_text()
