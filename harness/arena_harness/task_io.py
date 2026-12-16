"""Config from env, task loading (DynamoDB / local JSON) and workspace preparation."""

from __future__ import annotations

import io
import json
import os
import shutil
import zipfile
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

REQUIRED_ENV = ("MATCH_ID", "SIDE", "MODEL_KEY", "BEDROCK_ID", "TASK_ID", "ARTIFACTS_BUCKET", "TASKS_TABLE")
DEFAULT_TOOLS = ["files", "shell", "python"]
MAX_UNZIPPED_BYTES = 200 * 1024 * 1024


class ConfigError(Exception):
    pass


@dataclass
class Config:
    match_id: str
    side: str
    model_key: str
    bedrock_id: str
    task_id: str
    artifacts_bucket: str
    tasks_table: str
    region: str = "us-east-1"
    workspace: Path = Path("/workspace")

    @property
    def prefix(self) -> str:
        return f"matches/{self.match_id}/{self.side}/"

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Config:
        env = dict(os.environ if env is None else env)
        missing = [k for k in REQUIRED_ENV if not env.get(k)]
        if missing:
            raise ConfigError(f"missing required environment variables: {', '.join(missing)}")
        if env["SIDE"] not in ("red", "blue"):
            raise ConfigError(f"SIDE must be 'red' or 'blue', got {env['SIDE']!r}")
        return cls(
            match_id=env["MATCH_ID"],
            side=env["SIDE"],
            model_key=env["MODEL_KEY"],
            bedrock_id=env["BEDROCK_ID"],
            task_id=env["TASK_ID"],
            artifacts_bucket=env["ARTIFACTS_BUCKET"],
            tasks_table=env["TASKS_TABLE"],
            region=env.get("AWS_REGION") or env.get("AWS_DEFAULT_REGION") or "us-east-1",
            workspace=Path(env.get("WORKSPACE_DIR") or "/workspace"),
        )


def _plain(value):
    """Convert DynamoDB Decimals into int/float so the task is plain JSON data."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_plain(v) for v in value]
    return value


def load_task_dynamodb(table_name: str, task_id: str, region: str, resource=None) -> dict:
    import boto3

    resource = resource or boto3.resource("dynamodb", region_name=region)
    item = resource.Table(table_name).get_item(Key={"task_id": task_id}).get("Item")
    if not item:
        raise ConfigError(f"task {task_id!r} not found in table {table_name!r}")
    return normalize_task(_plain(item))


def load_task_file(path: str | Path) -> dict:
    return normalize_task(json.loads(Path(path).read_text()))


def normalize_task(task: dict) -> dict:
    if not task.get("prompt"):
        raise ConfigError("task has no prompt")
    task = dict(task)
    task.setdefault("task_id", "t-local")
    tools = task.get("tools")
    task["tools"] = list(DEFAULT_TOOLS) if tools is None else list(tools)
    return task


def safe_extract_zip(data: bytes, dest: Path) -> int:
    """Extract a zip into ``dest`` rejecting absolute paths, ``..`` traversal and zip bombs. Returns file count."""
    dest.mkdir(parents=True, exist_ok=True)
    root = dest.resolve()
    count = 0
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        if sum(i.file_size for i in zf.infolist()) > MAX_UNZIPPED_BYTES:
            raise ConfigError("workspace zip too large when unpacked")
        for info in zf.infolist():
            target = (root / info.filename).resolve()
            if target != root and root not in target.parents:
                raise ConfigError(f"unsafe path in workspace zip: {info.filename!r}")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
            count += 1
    return count


def prepare_workspace_s3(workspace: Path, bucket: str, key: str | None, region: str, client=None) -> None:
    workspace.mkdir(parents=True, exist_ok=True)
    if not key:
        return
    import boto3

    client = client or boto3.client("s3", region_name=region)
    body = client.get_object(Bucket=bucket, Key=key)["Body"].read()
    safe_extract_zip(body, workspace)


def prepare_workspace_local(workspace: Path, zip_path: str | None = None, src_dir: str | None = None) -> None:
    workspace.mkdir(parents=True, exist_ok=True)
    if zip_path:
        safe_extract_zip(Path(zip_path).read_bytes(), workspace)
    if src_dir:
        shutil.copytree(src_dir, workspace, dirs_exist_ok=True)
