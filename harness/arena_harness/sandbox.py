"""Workspace-confined tool implementations.

Everything here is plain Python (no Strands dependency) so it can be unit-tested
directly. ``strands_tools.py`` wraps these methods as Strands tools.

Confinement model
-----------------
* File tools resolve every path with ``realpath`` and reject anything that does not
  end up inside the workspace root (``..`` traversal, absolute paths elsewhere,
  symlinks pointing out).
* ``run_shell`` / ``run_python`` start with ``cwd`` = workspace root, a scrubbed
  environment (no AWS credentials), their own process group and a hard timeout.
  They are *not* a kernel-level jail: the container runs as a non-root user with no
  secrets in its environment, and that is the outer boundary.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path

MAX_OUTPUT_BYTES = 8 * 1024
CALL_TIMEOUT_S = 60.0
MAX_WRITE_BYTES = 1024 * 1024
MAX_LIST_ENTRIES = 500

POST_KILL_DRAIN_S = 2.0

_ENV_ALLOWLIST = ("PATH", "HOME", "LANG", "LC_ALL", "TZ", "TERM", "USER")
_SECRET_ENV_PREFIXES = ("AWS_", "ECS_")


# Process groups of tool calls currently running (pgid -> Popen), so a SIGTERM (ECS StopTask, 30 s grace) can kill
# them instead of waiting up to CALL_TIMEOUT_S for a worker thread blocked in communicate().
#
# Race handling:
# * Spawn window: Popen + registration (+ the shutdown re-check) happen atomically under _ACTIVE_LOCK, and
#   begin_shutdown() sets _SHUTTING_DOWN *before* it takes the lock to kill. So a SIGTERM is either seen by the
#   spawner (it kills the fresh group itself and refuses to run) or the spawner's group is already registered
#   when the handler kills. No group can slip through between spawn and registration.
# * Stale pgid: entries are removed under the same lock as soon as the leader is reaped, and the killer skips any
#   entry whose leader was already reaped (``returncode`` set), so a recycled pid/pgid is never signalled.
# The lock is re-entrant because the SIGTERM handler runs on the main thread, which may itself be inside
# run_subprocess holding the lock.
_ACTIVE_PROCS: dict[int, subprocess.Popen] = {}
_ACTIVE_PGIDS: set[int] = set()  # always the key set of _ACTIVE_PROCS (kept as a set for cheap inspection)
_ACTIVE_LOCK = threading.RLock()
_SHUTTING_DOWN = threading.Event()


def _kill_group(pgid: int) -> None:
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def kill_active_processes() -> None:
    """SIGKILL every process group started by run_subprocess that is still running. Never raises."""
    with _ACTIVE_LOCK:
        for pgid, proc in list(_ACTIVE_PROCS.items()):
            if proc.returncode is None:  # leader not reaped yet => pgid cannot have been recycled
                _kill_group(pgid)


def begin_shutdown() -> None:
    """Called from the SIGTERM handler: refuse new tool processes, then kill the running ones."""
    _SHUTTING_DOWN.set()
    kill_active_processes()


def reset_shutdown() -> None:
    """Clear the shutdown flag (test helper; a real process exits after SIGTERM)."""
    _SHUTTING_DOWN.clear()


def _spawn_registered(argv: list[str], cwd: Path, env: dict[str, str]) -> subprocess.Popen:
    """Popen + register the new group atomically; refuse (and kill) if shutdown has begun."""
    with _ACTIVE_LOCK:
        if _SHUTTING_DOWN.is_set():
            raise ToolError("harness is shutting down (SIGTERM); not starting a new process")
        proc = subprocess.Popen(  # noqa: S603 - argv is controlled by the harness
            argv,
            cwd=str(cwd),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        _ACTIVE_PROCS[proc.pid] = proc
        _ACTIVE_PGIDS.add(proc.pid)
        if _SHUTTING_DOWN.is_set():  # SIGTERM landed while we were spawning
            _kill_group(proc.pid)
    return proc


def _unregister(proc: subprocess.Popen) -> None:
    with _ACTIVE_LOCK:
        _ACTIVE_PROCS.pop(proc.pid, None)
        _ACTIVE_PGIDS.discard(proc.pid)


class ToolError(Exception):
    """A tool call failed (bad path, timeout, I/O error). Surfaced to the model as an error result."""


class PathEscapeError(ToolError):
    """The requested path resolves outside the workspace."""


def truncate(text: str, limit: int = MAX_OUTPUT_BYTES) -> str:
    """Truncate ``text`` to at most ``limit`` UTF-8 bytes (plus a short marker)."""
    raw = text.encode("utf-8", errors="replace")
    if len(raw) <= limit:
        return text
    cut = raw[:limit].decode("utf-8", errors="ignore")
    return f"{cut}\n... [truncated: output exceeded {limit} bytes]"


def scrubbed_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Minimal environment for child processes: never leaks AWS creds / task env vars."""
    env = {k: os.environ[k] for k in _ENV_ALLOWLIST if k in os.environ}
    env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if extra:
        env.update(extra)
    # Defence in depth: whatever the allowlist/extra produced, never pass task-role credentials or AWS config on.
    return {k: v for k, v in env.items() if not k.startswith(_SECRET_ENV_PREFIXES)}


def run_subprocess(
    argv: list[str],
    cwd: Path,
    timeout: float,
    max_output: int = MAX_OUTPUT_BYTES,
    env: dict[str, str] | None = None,
) -> tuple[int, str]:
    """Run ``argv`` in ``cwd``; return (exit_code, combined output truncated).

    Raises ``ToolError`` on timeout (the whole process group is killed). A non-positive ``timeout`` means the
    run budget is already spent: nothing is started and the call times out immediately.
    A descendant that escaped the process group (``setsid``) and still holds the output pipe cannot hang the
    caller: after the kill the pipe is drained for at most ``POST_KILL_DRAIN_S`` and then abandoned.
    """
    if timeout <= 0:
        raise ToolError("timed out after 0s: no time budget remaining")
    proc = _spawn_registered(argv, cwd, env if env is not None else scrubbed_env())
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            proc.kill()
        partial = exc.output
        try:
            partial, _ = proc.communicate(timeout=POST_KILL_DRAIN_S)
        except subprocess.TimeoutExpired as drain_exc:
            # An escaped descendant still holds the pipe open: abandon the rest of the output.
            partial = drain_exc.output or partial
            if proc.stdout is not None:
                proc.stdout.close()
            proc.poll()  # reap the shell if it already exited
        text = partial or exc.output or b""
        if isinstance(text, bytes):
            text = text.decode("utf-8", errors="replace")
        raise ToolError(f"timed out after {timeout:g}s; partial output:\n{truncate(text, max_output)}") from None
    except BaseException:
        # Interrupted (e.g. SIGTERM-driven SystemExit on this thread): never leave the group running.
        _kill_group(proc.pid)
        raise
    finally:
        _unregister(proc)
    return proc.returncode, truncate(out.decode("utf-8", errors="replace"), max_output)


class Sandbox:
    """File + process tools confined to ``root``."""

    def __init__(
        self,
        root: str | Path,
        call_timeout_s: float = CALL_TIMEOUT_S,
        max_output: int = MAX_OUTPUT_BYTES,
        deadline_fn: Callable[[], float | None] | None = None,
    ) -> None:
        self.root = Path(root).resolve()
        self.call_timeout_s = call_timeout_s
        self.max_output = max_output
        # Returns seconds remaining in the overall run (or None) so a tool call can never outlive it.
        self._deadline_fn = deadline_fn

    # ---- path handling -------------------------------------------------
    def resolve(self, path: str) -> Path:
        """Resolve ``path`` (relative to root, or absolute) and ensure it stays inside root."""
        if not isinstance(path, str) or not path.strip():
            raise ToolError("path must be a non-empty string")
        if "\x00" in path:
            raise PathEscapeError("path contains a NUL byte")
        candidate = Path(path)
        if not candidate.is_absolute():
            candidate = self.root / candidate
        resolved = Path(os.path.realpath(candidate))
        if resolved != self.root and self.root not in resolved.parents:
            raise PathEscapeError(f"path {path!r} is outside the workspace ({self.root})")
        return resolved

    def _timeout(self) -> float:
        timeout = self.call_timeout_s
        if self._deadline_fn is not None:
            remaining = self._deadline_fn()
            if remaining is not None:
                timeout = min(timeout, max(0.0, remaining))
        return timeout

    # ---- file tools ----------------------------------------------------
    def read_file(self, path: str, offset: int = 0) -> str:
        target = self.resolve(path)
        if not target.is_file():
            raise ToolError(f"not a file: {path}")
        data = target.read_bytes()
        offset = max(0, int(offset))
        chunk = data[offset : offset + self.max_output]
        text = chunk.decode("utf-8", errors="replace")
        end = offset + len(chunk)
        if end < len(data):
            text += f"\n... [truncated: showing bytes {offset}-{end} of {len(data)}; call again with offset={end}]"
        return text

    def write_file(self, path: str, content: str) -> str:
        target = self.resolve(path)
        if target == self.root or target.is_dir():
            raise ToolError(f"is a directory: {path}")
        raw = content.encode("utf-8")
        if len(raw) > MAX_WRITE_BYTES:
            raise ToolError(f"content too large ({len(raw)} bytes; max {MAX_WRITE_BYTES})")
        target.parent.mkdir(parents=True, exist_ok=True)
        # re-validate after mkdir in case a parent was a symlink created concurrently
        target = self.resolve(path)
        target.write_bytes(raw)
        return f"wrote {len(raw)} bytes to {target.relative_to(self.root)}"

    def list_dir(self, path: str = ".") -> str:
        target = self.resolve(path)
        if not target.is_dir():
            raise ToolError(f"not a directory: {path}")
        entries = sorted(target.iterdir(), key=lambda p: p.name)
        lines = [f"{e.name}/" if e.is_dir() else e.name for e in entries[:MAX_LIST_ENTRIES]]
        if len(entries) > MAX_LIST_ENTRIES:
            lines.append(f"... [{len(entries) - MAX_LIST_ENTRIES} more entries not shown]")
        return "\n".join(lines) if lines else "(empty directory)"

    # ---- process tools -------------------------------------------------
    def run_shell(self, command: str) -> str:
        code, out = run_subprocess(["bash", "-c", command], self.root, self._timeout(), self.max_output)
        return f"[exit code {code}]\n{out}" if out else f"[exit code {code}]"

    def run_python(self, code: str) -> str:
        rc, out = run_subprocess([sys.executable, "-c", code], self.root, self._timeout(), self.max_output)
        return f"[exit code {rc}]\n{out}" if out else f"[exit code {rc}]"

    # ---- helpers -------------------------------------------------------
    def run_check(self, command: str, timeout: float = 300.0, max_output: int = 4096) -> tuple[bool, str]:
        """Run the task's check command in the workspace. Returns (passed, truncated output)."""
        try:
            code, out = run_subprocess(["bash", "-c", command], self.root, timeout, max_output)
        except ToolError as exc:
            return False, truncate(f"check failed: {exc}", max_output)
        return code == 0, out
