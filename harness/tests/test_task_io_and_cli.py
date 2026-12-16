"""Config, task loading, workspace unpacking, S3/DynamoDB wiring (mocked) and the --local CLI."""

from __future__ import annotations

import io
import json
import zipfile
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from arena_harness import cli
from arena_harness.storage import S3Storage
from arena_harness.task_io import (
    Config,
    ConfigError,
    load_task_dynamodb,
    prepare_workspace_s3,
    safe_extract_zip,
)

ENV = {
    "MATCH_ID": "m-abcdef123456",
    "SIDE": "blue",
    "MODEL_KEY": "ergo",
    "BEDROCK_ID": "us.amazon.ergo-1.0",
    "TASK_ID": "t-1a2b3c4d",
    "ARTIFACTS_BUCKET": "llm-arena-artifacts-123",
    "TASKS_TABLE": "llm-arena-tasks",
}


def make_zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def test_config_from_env_defaults_region():
    cfg = Config.from_env(ENV)
    assert cfg.region == "us-east-1" and cfg.workspace.as_posix() == "/workspace"
    assert cfg.prefix == "matches/m-abcdef123456/blue/"
    assert Config.from_env({**ENV, "AWS_REGION": "us-west-2"}).region == "us-west-2"


def test_config_requires_all_vars_and_valid_side():
    with pytest.raises(ConfigError, match="TASKS_TABLE"):
        Config.from_env({k: v for k, v in ENV.items() if k != "TASKS_TABLE"})
    with pytest.raises(ConfigError, match="SIDE"):
        Config.from_env({**ENV, "SIDE": "green"})


def test_dynamodb_task_load_converts_decimals():
    table = MagicMock()
    table.get_item.return_value = {
        "Item": {
            "task_id": "t-1a2b3c4d",
            "prompt": "p",
            "tools": ["files"],
            "limits": {"max_turns": Decimal("40"), "timeout_s": Decimal("900"), "max_tokens": Decimal("200000")},
        }
    }
    resource = MagicMock()
    resource.Table.return_value = table
    task = load_task_dynamodb("llm-arena-tasks", "t-1a2b3c4d", "us-east-1", resource=resource)
    resource.Table.assert_called_once_with("llm-arena-tasks")
    table.get_item.assert_called_once_with(Key={"task_id": "t-1a2b3c4d"})
    assert task["limits"]["max_turns"] == 40 and isinstance(task["limits"]["max_turns"], int)


def test_dynamodb_missing_task():
    resource = MagicMock()
    resource.Table.return_value.get_item.return_value = {}
    with pytest.raises(ConfigError, match="not found"):
        load_task_dynamodb("t", "t-x", "us-east-1", resource=resource)


def test_workspace_zip_download_and_unpack(tmp_path):
    client = MagicMock()
    client.get_object.return_value = {"Body": io.BytesIO(make_zip({"src/app.py": "x=1\n", "README.md": "hi"}))}
    prepare_workspace_s3(tmp_path / "ws", "bucket", "tasks/t-1/workspace.zip", "us-east-1", client=client)
    client.get_object.assert_called_once_with(Bucket="bucket", Key="tasks/t-1/workspace.zip")
    assert (tmp_path / "ws" / "src" / "app.py").read_text() == "x=1\n"


def test_no_workspace_key_creates_empty_workspace(tmp_path):
    client = MagicMock()
    prepare_workspace_s3(tmp_path / "ws", "bucket", None, "us-east-1", client=client)
    assert (tmp_path / "ws").is_dir() and not any((tmp_path / "ws").iterdir())
    client.get_object.assert_not_called()


def test_zip_slip_rejected(tmp_path):
    with pytest.raises(ConfigError, match="unsafe"):
        safe_extract_zip(make_zip({"../evil.txt": "x"}), tmp_path / "ws")
    assert not (tmp_path / "evil.txt").exists()


def test_s3_storage_uses_key_and_content_type():
    client = MagicMock()
    S3Storage("bkt", client=client).put("matches/m/red/result.json", b"{}", "application/json")
    client.put_object.assert_called_once_with(
        Bucket="bkt", Key="matches/m/red/result.json", Body=b"{}", ContentType="application/json"
    )


def test_cloud_entrypoint_wiring_with_mocked_aws(tmp_path, monkeypatch):
    """Full run_cloud(): env -> DynamoDB task -> S3 workspace -> stubbed model -> S3 artifacts. No network."""
    task = {
        "task_id": "t-1a2b3c4d",
        "prompt": "write a file",
        "tools": ["files"],
        "check_command": "test -f out.txt",
        "workspace_s3_key": "tasks/t-1a2b3c4d/workspace.zip",
        "limits": {"max_turns": 5, "timeout_s": 30, "max_tokens": 9999},
    }
    dynamo, s3 = MagicMock(), MagicMock()
    dynamo.Table.return_value.get_item.return_value = {"Item": task}
    s3.get_object.return_value = {"Body": io.BytesIO(make_zip({"seed.txt": "seed"}))}

    import boto3

    monkeypatch.setattr(boto3, "resource", lambda *a, **k: dynamo)
    monkeypatch.setattr(boto3, "client", lambda *a, **k: s3)
    from arena_harness.stub_model import StubModel

    monkeypatch.setattr(
        cli,
        "bedrock_model_factory",
        lambda cfg, t: StubModel(
            [{"tool_calls": [{"name": "write_file", "input": {"path": "out.txt", "content": "1"}}]}, {"text": "done"}]
        ),
    )
    result = cli.run_cloud({**ENV, "WORKSPACE_DIR": str(tmp_path / "workspace")})
    puts = {c.kwargs["Key"]: c.kwargs for c in s3.put_object.call_args_list}
    assert all(c.kwargs["Bucket"] == "llm-arena-artifacts-123" for c in s3.put_object.call_args_list)
    base = "matches/m-abcdef123456/blue/"
    assert {base + "result.json", base + "progress.json", base + "transcript.jsonl", base + "workspace.diff"} <= set(
        puts
    )
    assert json.loads(puts[base + "result.json"]["Body"]) == result
    assert result["status"] == "finished" and result["kpis"]["check_passed"] is True
    assert result["kpis"]["files_changed"] == 1  # out.txt; seed.txt was in the initial snapshot


def test_local_cli_with_stub_model_writes_all_artifacts(tmp_path, capsys):
    task_file = tmp_path / "task.json"
    task_file.write_text(
        json.dumps(
            {
                "task_id": "t-1",
                "prompt": "hello",
                "tools": ["files"],
                "check_command": "test -f STUB_NOTE.txt",
                "limits": {"max_turns": 10, "timeout_s": 30, "max_tokens": 50000},
            }
        )
    )
    out = tmp_path / "out"
    rc = cli.main(
        [
            "--local",
            "--task-file",
            str(task_file),
            "--out-dir",
            str(out),
            "--stub-model",
            "--match-id",
            "m-000000000001",
            "--side",
            "blue",
            "--model-key",
            "opus-5-5",
        ]
    )
    assert rc == 0
    base = out / "matches" / "m-000000000001" / "blue"
    assert sorted(p.name for p in base.iterdir()) == [
        "progress.json",
        "result.json",
        "transcript.jsonl",
        "workspace.diff",
    ]
    result = json.loads((base / "result.json").read_text())
    assert result["status"] == "finished" and result["model_key"] == "opus-5-5"
    assert result["bedrock_id"] == "us.anthropic.claude-opus-5-5"
    assert result["kpis"]["check_passed"] is True and result["kpis"]["files_changed"] == 1
    assert "STUB_NOTE.txt" in (base / "workspace.diff").read_text()
    assert json.loads(capsys.readouterr().out)["status"] == "finished"


def test_local_cli_custom_script_and_missing_task_file(tmp_path):
    script = tmp_path / "script.json"
    script.write_text(json.dumps([{"text": "custom", "usage": {"input": 7, "output": 3}}]))
    task_file = tmp_path / "task.json"
    task_file.write_text(json.dumps({"prompt": "hi"}))
    assert (
        cli.main(
            ["--local", "--task-file", str(task_file), "--out-dir", str(tmp_path / "o"), "--stub-model", str(script)]
        )
        == 0
    )
    result = json.loads((tmp_path / "o/matches/m-local/red/result.json").read_text())
    assert result["final_answer"] == "custom" and result["kpis"]["input_tokens"] == 7
    assert cli.main(["--local", "--out-dir", str(tmp_path / "o2")]) == 2  # --task-file required


def test_local_cli_bad_task_file_still_writes_error_result(tmp_path):
    rc = cli.main(
        ["--local", "--task-file", str(tmp_path / "missing.json"), "--out-dir", str(tmp_path / "o"), "--stub-model"]
    )
    assert rc == 0
    result = json.loads((tmp_path / "o/matches/m-local/red/result.json").read_text())
    assert result["status"] == "error"


def test_cloud_missing_env_exits_2(monkeypatch):
    for k in ENV:
        monkeypatch.delenv(k, raising=False)
    assert cli.main([]) == 2
