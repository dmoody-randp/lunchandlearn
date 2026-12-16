"""Contestant run orchestration. ``run_contestant`` ALWAYS writes result.json (SPEC §5)."""

from __future__ import annotations

import asyncio
import json
import tempfile
import threading
import time
import traceback
from collections.abc import Callable
from pathlib import Path

from .diffing import diff_workspaces, snapshot
from .hooks import ArenaHooks
from .prompts import build_system_prompt
from .run_state import PHASE_DONE, PHASE_RUNNING, STATUS_TIMEOUT, Limits, RunState, utcnow
from .sandbox import Sandbox, truncate
from .storage import Storage
from .strands_tools import build_tools
from .task_io import Config

CHECK_TIMEOUT_S = 300.0
CHECK_OUTPUT_BYTES = 4 * 1024
TIMEOUT_GRACE_S = 30.0
RESULT_WRITE_ATTEMPTS = 3
MAX_OUTPUT_TOKENS_PER_RESPONSE = 8192

FINISHED_STOP_REASONS = {"end_turn", "stop_sequence"}


def build_result(cfg: Config, state: RunState, *, status: str, error: str | None, started_at: str, check: dict) -> dict:
    """Assemble ContestantResult exactly as specified in SPEC §5."""
    return {
        "match_id": cfg.match_id,
        "side": cfg.side,
        "model_key": cfg.model_key,
        "bedrock_id": cfg.bedrock_id,
        "status": status,
        "final_answer": state.final_answer,
        "error": error,
        "kpis": {
            "turns": state.turns,
            "tool_calls": state.tool_calls,
            "tool_errors": state.tool_errors,
            "input_tokens": state.input_tokens,
            "output_tokens": state.output_tokens,
            "cost_usd": state.cost_usd,
            "wall_clock_s": round(state.wall_clock_s, 1),
            "check_passed": check.get("passed"),
            "check_output": check.get("output"),
            "files_changed": check.get("files_changed", 0),
        },
        "started_at": started_at,
        "finished_at": utcnow(),
    }


def _run_agent(state: RunState, model, sandbox: Sandbox, task: dict) -> tuple[str, str | None]:
    """Run the Strands agent under the configured limits. Returns (status, error)."""
    from strands import Agent
    from strands.tools.executors import SequentialToolExecutor

    hooks = ArenaHooks(state)
    agent = Agent(
        model=model,
        system_prompt=build_system_prompt(state.limits),
        tools=build_tools(sandbox, task["tools"]),
        hooks=[hooks],
        callback_handler=None,
        tool_executor=SequentialToolExecutor(),
        load_tools_from_directory=False,
    )
    cancel = threading.Event()

    def on_timeout() -> None:
        state.mark_timeout_if_running()
        cancel.set()

    timer = threading.Timer(max(0.0, state.remaining_s()), on_timeout)
    timer.daemon = True

    async def go():
        # asyncio timeout is a backstop for a model call that ignores cancellation.
        return await asyncio.wait_for(
            agent.invoke_async(task["prompt"], cancel_signal=cancel),
            timeout=max(0.0, state.remaining_s()) + TIMEOUT_GRACE_S,
        )

    state.set_phase(PHASE_RUNNING, "Waiting for model…")
    timer.start()
    try:
        result = asyncio.run(go())
    except TimeoutError:
        state.set_limit(STATUS_TIMEOUT)
        return state.limit_status or STATUS_TIMEOUT, None
    except Exception as exc:  # noqa: BLE001 - any agent/model failure becomes status=error
        if state.limit_status:
            return state.limit_status, None
        return "error", f"{type(exc).__name__}: {exc}"
    finally:
        state.mark_done()
        timer.cancel()
        hooks.sync_usage(agent)

    if state.limit_status:
        return state.limit_status, None
    if result.stop_reason in FINISHED_STOP_REASONS:
        return "finished", None
    return "error", f"agent stopped unexpectedly (stop_reason={result.stop_reason})"


def run_contestant(
    cfg: Config,
    storage: Storage,
    *,
    load_task: Callable[[], dict],
    prepare_workspace: Callable[[dict], None],
    model_factory: Callable[[Config, dict], object],
    check_timeout_s: float = CHECK_TIMEOUT_S,
    snapshot_dir: Path | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> dict:
    """Run one contestant end to end and return the ContestantResult that was written to storage.

    Every stage is individually guarded so that result.json is written no matter what failed.
    """
    started_at = utcnow()
    state = RunState(
        match_id=cfg.match_id,
        side=cfg.side,
        model_key=cfg.model_key,
        limits=Limits(),
        storage=storage,
        prefix=cfg.prefix,
        clock=clock,
    )
    status, error = "error", None
    check: dict = {"passed": None, "output": None, "files_changed": 0}
    own_tmp = None
    task: dict | None = None
    workspace = cfg.workspace

    # Write progress.json before anything slow (task load, workspace download, model calls) so the UI can show
    # "starting" as soon as the container is alive.
    state.set_action("Loading task")
    state.maybe_flush(force=True)

    try:
        task = load_task()
        state.limits = Limits.from_task(task.get("limits"))
        state.restart_clock()  # the limits clock starts once the task (and its limits) are known
        state.set_action("Downloading workspace")
        state.maybe_flush(force=True)
        prepare_workspace(task)
        state.set_action("Preparing workspace")
        state.maybe_flush(force=True)  # the snapshot copy can be slow for a big workspace; make the step visible
        workspace.mkdir(parents=True, exist_ok=True)
        if snapshot_dir is None:
            own_tmp = tempfile.TemporaryDirectory(prefix="ws-initial-")
            snapshot_dir = Path(own_tmp.name) / "initial"
        snapshot(workspace, snapshot_dir)
        sandbox = Sandbox(workspace, deadline_fn=state.remaining_s)
        state.set_action("Preparing model")
        state.maybe_flush(force=True)
        model = model_factory(cfg, task)
        status, error = _run_agent(state, model, sandbox, task)
    except BaseException as exc:  # noqa: BLE001 - incl. SIGTERM-driven SystemExit; result.json must still be written
        status = "error"
        error = f"{type(exc).__name__}: {exc}"
        state.event("model", error=error, traceback=truncate(traceback.format_exc(), 4096))
    finally:
        state.wall_clock_s = state.elapsed()
        state.mark_done()
        diff_text = _finalize_workspace(state, workspace, snapshot_dir, task, check, check_timeout_s, storage, cfg)
        _write_artifacts(cfg, state, storage, diff_text, status)
        if own_tmp is not None:
            own_tmp.cleanup()

    result = build_result(cfg, state, status=status, error=error, started_at=started_at, check=check)
    _put_with_retry(storage, cfg.prefix + "result.json", json.dumps(result, indent=2).encode(), "application/json")
    return result


def _finalize_workspace(state, workspace, snapshot_dir, task, check, check_timeout_s, storage, cfg) -> str:
    """Compute the diff and run the task check; never raises."""
    diff_text = ""
    try:
        if snapshot_dir is not None and snapshot_dir.exists():
            diff_text, check["files_changed"] = diff_workspaces(snapshot_dir, workspace)
    except Exception as exc:  # noqa: BLE001
        diff_text = f"# diff failed: {type(exc).__name__}: {exc}\n"
    command = (task or {}).get("check_command")
    if command and workspace.exists():
        try:
            passed, output = Sandbox(workspace).run_check(command, check_timeout_s, CHECK_OUTPUT_BYTES)
            check["passed"], check["output"] = passed, output
        except Exception as exc:  # noqa: BLE001
            check["passed"], check["output"] = False, truncate(f"check could not run: {exc}", CHECK_OUTPUT_BYTES)
        state.event("check", command=command, passed=check["passed"], output=check["output"])
    return diff_text


def _write_artifacts(cfg: Config, state: RunState, storage: Storage, diff_text: str, status: str) -> None:
    state.phase = PHASE_DONE
    state.last_action = "finished" if status == "finished" else f"stopped: {status}"
    for key, body, ctype in (
        ("workspace.diff", diff_text.encode("utf-8"), "text/plain"),
        ("transcript.jsonl", state.transcript_bytes(), "application/x-ndjson"),
        ("progress.json", json.dumps(state.progress()).encode(), "application/json"),
    ):
        try:
            _put_with_retry(storage, cfg.prefix + key, body, ctype)
        except Exception:  # noqa: BLE001 - result.json matters most; keep going
            traceback.print_exc()


def _put_with_retry(storage: Storage, key: str, body: bytes, content_type: str) -> None:
    last: Exception | None = None
    for attempt in range(RESULT_WRITE_ATTEMPTS):
        try:
            storage.put(key, body, content_type)
            return
        except Exception as exc:  # noqa: BLE001
            last = exc
            if attempt + 1 < RESULT_WRITE_ATTEMPTS:
                time.sleep(0.5 * (attempt + 1))
    assert last is not None
    raise last
