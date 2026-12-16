"""progress.json is written at process start (phase "starting") and walks starting -> running -> done."""

from __future__ import annotations

import json

from arena_harness.run_state import Limits, RunState
from arena_harness.runner import run_contestant
from arena_harness.stub_model import StubModel
from tests.conftest import MemoryStorage, make_task, tool_turn

PROGRESS_KEY = "matches/m-abcdef123456/red/progress.json"


class RecordingStorage(MemoryStorage):
    """MemoryStorage that also keeps every progress.json body, in write order."""

    def __init__(self) -> None:
        super().__init__()
        self.progress_history: list[dict] = []

    def put(self, key, body, content_type="application/octet-stream"):
        super().put(key, body, content_type)
        if key == PROGRESS_KEY:
            self.progress_history.append(json.loads(body))


def test_initial_progress_written_before_task_load_workspace_download_and_model_call(cfg, tmp_path):
    storage = RecordingStorage()
    seen: dict[str, dict | None] = {}

    def snapshot_at(stage):
        seen[stage] = storage.json(PROGRESS_KEY) if PROGRESS_KEY in storage.objects else None

    def load_task():
        snapshot_at("load_task")
        return make_task()

    def prepare(_task):
        snapshot_at("prepare_workspace")
        cfg.workspace.mkdir(parents=True, exist_ok=True)

    def model_factory(_cfg, _task):
        snapshot_at("model_factory")
        return StubModel([{"text": "done"}])

    run_contestant(
        cfg,
        storage,
        load_task=load_task,
        prepare_workspace=prepare,
        model_factory=model_factory,
        snapshot_dir=tmp_path / "snap",
    )

    # progress.json already existed, phase "starting", before every slow step and before any model call.
    first = storage.progress_history[0]
    assert storage.puts[0] == PROGRESS_KEY  # the very first write of the whole run
    assert first["phase"] == "starting" and first["turns"] == 0 and first["tokens"] == 0
    assert first["started_at"] and first["updated_at"]
    for stage in ("load_task", "prepare_workspace", "model_factory"):
        assert seen[stage] is not None, stage
        assert seen[stage]["phase"] == "starting", stage
    assert seen["prepare_workspace"]["last_action"] == "Downloading workspace"


def test_initial_progress_is_present_when_the_first_model_call_happens(run):
    storage = RecordingStorage()
    first_call: list[dict] = []

    class Probe(StubModel):
        def stream(self, *args, **kwargs):
            if not first_call:
                first_call.append(storage.json(PROGRESS_KEY))
            return super().stream(*args, **kwargs)

    run(script=[{"text": "ok"}], storage=storage, model_factory=lambda c, t: Probe([{"text": "ok"}]))
    assert first_call, "model was never called"
    assert first_call[0]["started_at"]
    assert first_call[0]["phase"] == "running"
    assert first_call[0]["turns"] == 1 and first_call[0]["last_action"] == "Waiting for model…"


def test_phase_transitions_starting_running_done(run):
    storage = RecordingStorage()
    run(script=[tool_turn("list_dir", path="."), {"text": "all done"}], storage=storage)
    phases = [p["phase"] for p in storage.progress_history]
    assert phases[0] == "starting"
    assert phases[-1] == "done"
    assert "running" in phases
    # monotonic: starting* then running* then done
    order = {"starting": 0, "running": 1, "done": 2}
    assert [order[p] for p in phases] == sorted(order[p] for p in phases)
    assert storage.progress_history[-1]["last_action"] == "finished"


def test_last_action_is_meaningful_while_running(run):
    storage = RecordingStorage()
    run(script=[tool_turn("list_dir", path="."), {"text": "all done"}], storage=storage)
    actions = [p["last_action"] for p in storage.progress_history]
    assert "Loading task" in actions
    assert "Downloading workspace" in actions
    assert "Waiting for model…" in actions


def test_tool_name_is_reported_as_last_action_on_the_next_flush():
    now = [0.0]
    storage = RecordingStorage()
    state = RunState(
        match_id="m-abcdef123456",
        side="red",
        model_key="ergo",
        limits=Limits(),
        storage=storage,
        prefix="matches/m-abcdef123456/red/",
        clock=lambda: now[0],
    )
    state.maybe_flush(force=True)
    state.set_phase("running")
    state.record_tool_call("run_shell: pytest -q")
    now[0] += 3.1
    assert state.maybe_flush() is True
    assert storage.progress_history[-1]["phase"] == "running"
    assert storage.progress_history[-1]["last_action"] == "run_shell: pytest -q"


def test_model_call_start_flushes_even_inside_the_throttle_window(run):
    """Each model call start forces a flush, so 'Waiting for model…' shows even with a frozen clock."""
    storage = RecordingStorage()
    run(script=[tool_turn("list_dir", path="."), tool_turn("list_dir", path="."), {"text": "x"}], storage=storage)
    waiting = [p for p in storage.progress_history if p["last_action"] == "Waiting for model…"]
    assert sorted({p["turns"] for p in waiting}) == [1, 2, 3]
