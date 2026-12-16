"""result.json is written even when the agent / task loading / workspace setup raises."""

from __future__ import annotations

import pytest

from arena_harness.cli import Terminated
from tests.conftest import MemoryStorage, make_task, tool_turn

RESULT_KEY = "matches/m-abcdef123456/red/result.json"


def test_model_raises_midrun_still_writes_result_with_status_error(run):
    script = [tool_turn("write_file", path="partial.txt", content="work in progress"), {"raise": "Bedrock exploded"}]
    result, storage = run(make_task(check_command="test -f partial.txt"), script)
    stored = storage.json(RESULT_KEY)
    assert stored["status"] == "error"
    assert "Bedrock exploded" in stored["error"]
    assert stored["kpis"]["turns"] == 2 and stored["kpis"]["tool_calls"] == 1
    assert stored["kpis"]["files_changed"] == 1 and stored["kpis"]["check_passed"] is True  # partial work still scored
    assert stored == result


def test_agent_construction_failure(run):
    def boom(cfg, task):
        raise RuntimeError("no credentials")

    result, storage = run(model_factory=boom)
    assert result["status"] == "error" and "no credentials" in result["error"]
    assert storage.json(RESULT_KEY)["status"] == "error"


def test_task_load_failure_before_anything_is_set_up(run):
    def boom():
        raise LookupError("task t-x not found")

    result, storage = run(load_task=boom)
    assert result["status"] == "error" and "not found" in result["error"]
    assert result["kpis"]["turns"] == 0 and result["kpis"]["check_passed"] is None
    assert RESULT_KEY in storage.objects


def test_workspace_download_failure(run):
    def boom(task):
        raise OSError("S3 NoSuchKey")

    result, storage = run(prepare_workspace=boom)
    assert result["status"] == "error" and "NoSuchKey" in result["error"]
    assert RESULT_KEY in storage.objects


def test_sigterm_style_interrupt_still_writes_result(run):
    def interrupted(cfg, task):
        raise Terminated("terminated by SIGTERM")

    result, storage = run(model_factory=interrupted)
    assert result["status"] == "error" and "terminated" in result["error"]
    assert RESULT_KEY in storage.objects


def test_progress_storage_failures_do_not_prevent_result(run, monkeypatch):
    monkeypatch.setattr("arena_harness.runner.time.sleep", lambda s: None)

    class FlakyStorage(MemoryStorage):
        def put(self, key, body, content_type="application/octet-stream"):
            if key.endswith(("progress.json", "transcript.jsonl", "workspace.diff")):
                raise ConnectionError("S3 unreachable")
            super().put(key, body, content_type)

    result, storage = run(script=[{"text": "done"}], storage=FlakyStorage())
    assert result["status"] == "finished"
    assert RESULT_KEY in storage.objects


def test_result_write_is_retried(run, monkeypatch):
    monkeypatch.setattr("arena_harness.runner.time.sleep", lambda s: None)

    class FailOnce(MemoryStorage):
        failed = False

        def put(self, key, body, content_type="application/octet-stream"):
            if key.endswith("result.json") and not self.failed:
                self.failed = True
                raise ConnectionError("blip")
            super().put(key, body, content_type)

    _, storage = run(script=[{"text": "done"}], storage=FailOnce())
    assert storage.json(RESULT_KEY)["status"] == "finished"


def test_unwritable_result_surfaces_as_exception(run, monkeypatch):
    monkeypatch.setattr("arena_harness.runner.time.sleep", lambda s: None)

    class Dead(MemoryStorage):
        def put(self, key, body, content_type="application/octet-stream"):
            raise ConnectionError("down")

    with pytest.raises(ConnectionError):
        run(script=[{"text": "done"}], storage=Dead())
