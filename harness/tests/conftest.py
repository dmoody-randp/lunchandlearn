"""Shared helpers: run the full contestant pipeline against a scripted stub model (no network, no AWS)."""

from __future__ import annotations

import json

import pytest

from arena_harness.runner import run_contestant
from arena_harness.storage import LocalStorage
from arena_harness.stub_model import StubModel
from arena_harness.task_io import Config


class MemoryStorage:
    """In-memory Storage recording every put (key -> latest body) and the order of keys written."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.puts: list[str] = []

    def put(self, key, body, content_type="application/octet-stream"):
        self.puts.append(key)
        self.objects[key] = body

    def json(self, key):
        return json.loads(self.objects[key])


def make_task(**overrides) -> dict:
    task = {
        "task_id": "t-test0001",
        "name": "test task",
        "type": "coding",
        "difficulty": "easy",
        "prompt": "Do the thing.",
        "tools": ["files", "shell", "python"],
        "check_command": None,
        "limits": {"max_turns": 10, "timeout_s": 30, "max_tokens": 100_000},
    }
    task.update(overrides)
    return task


@pytest.fixture
def cfg(tmp_path) -> Config:
    return Config(
        match_id="m-abcdef123456",
        side="red",
        model_key="sonnet-5-5",
        bedrock_id="us.anthropic.claude-sonnet-5-5",
        task_id="t-test0001",
        artifacts_bucket="bucket",
        tasks_table="llm-arena-tasks",
        workspace=tmp_path / "workspace",
    )


@pytest.fixture
def run(cfg, tmp_path):
    """run(task, script, **kw) -> (result, storage). Pass storage=... or load_task=... to override."""

    def _run(task=None, script=None, *, storage=None, workspace_files=None, **kw):
        task = task if task is not None else make_task()
        storage = storage if storage is not None else MemoryStorage()

        def prepare(_task):
            cfg.workspace.mkdir(parents=True, exist_ok=True)
            for rel, content in (workspace_files or {}).items():
                path = cfg.workspace / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content)

        kwargs = {
            "load_task": lambda: task,
            "prepare_workspace": prepare,
            "model_factory": lambda c, t: StubModel(script or []),
            "snapshot_dir": tmp_path / "snap",
        }
        kwargs.update(kw)
        result = run_contestant(cfg, storage, **kwargs)
        return result, storage

    return _run


@pytest.fixture
def local_storage(tmp_path):
    return LocalStorage(tmp_path / "out")


def tool_turn(name, **inp):
    return {"tool_calls": [{"name": name, "input": inp}]}
