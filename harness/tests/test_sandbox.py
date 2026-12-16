"""Tool confinement: path traversal is rejected, subprocess limits hold."""

from __future__ import annotations

import os

import pytest

from arena_harness.sandbox import MAX_OUTPUT_BYTES, PathEscapeError, Sandbox, ToolError, truncate
from arena_harness.strands_tools import build_tools, tool_names_for
from tests.conftest import tool_turn


@pytest.fixture
def sb(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "hello.txt").write_text("hi there\n")
    (tmp_path / "secret.txt").write_text("TOP SECRET")  # sibling of the workspace, must be unreachable
    return Sandbox(root)


@pytest.mark.parametrize(
    "bad",
    ["../secret.txt", "a/../../secret.txt", "../../../../etc/passwd", "/etc/passwd", "/", "..", "sub/../../.."],
)
def test_path_traversal_rejected_for_every_file_tool(sb, bad):
    with pytest.raises(PathEscapeError):
        sb.read_file(bad)
    with pytest.raises(PathEscapeError):
        sb.write_file(bad, "pwned")
    with pytest.raises(PathEscapeError):
        sb.list_dir(bad)


def test_traversal_write_creates_nothing_outside(sb, tmp_path):
    with pytest.raises(PathEscapeError):
        sb.write_file("../evil.txt", "x")
    assert not (tmp_path / "evil.txt").exists()


def test_symlink_escape_rejected(sb, tmp_path):
    os.symlink(tmp_path / "secret.txt", sb.root / "link.txt")
    os.symlink(tmp_path, sb.root / "linkdir")
    with pytest.raises(PathEscapeError):
        sb.read_file("link.txt")
    with pytest.raises(PathEscapeError):
        sb.write_file("linkdir/new.txt", "x")
    assert not (tmp_path / "new.txt").exists()


def test_nul_and_empty_paths_rejected(sb):
    with pytest.raises(ToolError):
        sb.read_file("a\x00b")
    with pytest.raises(ToolError):
        sb.read_file("")


def test_absolute_path_inside_workspace_is_allowed(sb):
    assert "hi there" in sb.read_file(str(sb.root / "hello.txt"))


def test_file_roundtrip_and_listing(sb):
    sb.write_file("pkg/mod.py", "x = 1\n")
    assert sb.read_file("pkg/mod.py") == "x = 1\n"
    assert sb.list_dir(".").splitlines() == ["hello.txt", "pkg/"]
    assert sb.list_dir("pkg") == "mod.py"


def test_read_file_truncates_and_supports_offset(sb):
    sb.write_file("big.txt", "a" * (MAX_OUTPUT_BYTES + 100))
    out = sb.read_file("big.txt")
    assert "truncated" in out and f"offset={MAX_OUTPUT_BYTES}" in out
    rest = sb.read_file("big.txt", offset=MAX_OUTPUT_BYTES)
    assert rest == "a" * 100


def test_shell_runs_in_workspace_and_output_is_truncated(sb):
    out = sb.run_shell("pwd && cat hello.txt")
    assert str(sb.root) in out and "hi there" in out and "[exit code 0]" in out
    big = sb.run_shell("head -c 50000 /dev/zero | tr '\\0' 'x'")
    assert "truncated" in big
    assert len(big.encode()) < MAX_OUTPUT_BYTES + 200


def test_shell_nonzero_exit_is_reported_not_raised(sb):
    assert "[exit code 3]" in sb.run_shell("exit 3")


def test_shell_timeout_kills_process_and_raises(tmp_path):
    sb = Sandbox(tmp_path, call_timeout_s=1)
    with pytest.raises(ToolError, match="timed out"):
        sb.run_shell("echo started; sleep 30")


def test_python_tool_runs_in_workspace(sb):
    out = sb.run_python("import os; print(os.getcwd()); print(open('hello.txt').read().strip())")
    assert str(sb.root) in out and "hi there" in out


def test_python_timeout(tmp_path):
    sb = Sandbox(tmp_path, call_timeout_s=1)
    with pytest.raises(ToolError, match="timed out"):
        sb.run_python("import time; time.sleep(30)")


def test_call_timeout_is_capped_by_remaining_run_time(tmp_path):
    sb = Sandbox(tmp_path, call_timeout_s=60, deadline_fn=lambda: 1.0)
    with pytest.raises(ToolError, match="timed out after 1s"):
        sb.run_shell("sleep 30")


def test_child_processes_do_not_see_aws_credentials(sb, monkeypatch):
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "supersecret")
    monkeypatch.setenv("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", "/v2/credentials/abc")
    out = sb.run_shell("env")
    assert "supersecret" not in out and "AWS_" not in out
    assert "supersecret" not in sb.run_python("import os; print(dict(os.environ))")


def test_truncate_helper_is_byte_based():
    assert truncate("é" * 10, 100) == "é" * 10
    assert "truncated" in truncate("é" * 100, 10)


def test_tool_groups_map_to_exactly_the_listed_tools(sb):
    assert tool_names_for(["files"]) == ["read_file", "write_file", "list_dir"]
    assert tool_names_for(["shell", "python"]) == ["run_shell", "run_python"]
    names = [t.tool_name for t in build_tools(sb, ["shell"])]
    assert names == ["run_shell"]
    assert build_tools(sb, []) == []


def test_traversal_through_the_agent_is_a_tool_error_and_leaks_nothing(run, cfg, tmp_path):
    (tmp_path / "secret.txt").write_text("TOP SECRET")
    script = [
        tool_turn("read_file", path="../secret.txt"),
        tool_turn("write_file", path="../planted.txt", content="x"),
        tool_turn("list_dir", path="/"),
        {"text": "gave up"},
    ]
    result, storage = run(script=script)
    assert result["status"] == "finished"
    assert result["kpis"]["tool_calls"] == 3
    assert result["kpis"]["tool_errors"] == 3
    assert not (tmp_path / "planted.txt").exists()
    assert b"TOP SECRET" not in storage.objects["matches/m-abcdef123456/red/transcript.jsonl"]


def test_tool_not_listed_on_task_is_unavailable(run):
    # task only allows "files": run_shell must not execute
    task = {"tools": ["files"]}
    from tests.conftest import make_task

    result, _ = run(make_task(**task), [tool_turn("run_shell", command="touch pwned"), {"text": "ok"}])
    assert result["kpis"]["tool_errors"] == 1
    assert result["kpis"]["files_changed"] == 0


def test_kill_active_processes_unblocks_a_long_running_tool_call(tmp_path):
    """SIGTERM handler support: a worker thread blocked in a 60 s shell call returns promptly once killed."""
    import threading
    import time

    from arena_harness.sandbox import kill_active_processes, run_subprocess

    outcome = {}

    def worker():
        outcome["result"] = run_subprocess(["bash", "-c", "sleep 30"], tmp_path, timeout=60)

    t = threading.Thread(target=worker)
    t.start()
    time.sleep(0.5)
    start = time.monotonic()
    kill_active_processes()
    t.join(timeout=5)
    assert not t.is_alive()
    assert time.monotonic() - start < 5
    assert outcome["result"][0] != 0
