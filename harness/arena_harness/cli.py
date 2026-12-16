"""Entrypoint: ``python -m arena_harness`` (Fargate) or ``python -m arena_harness --local ...``."""

from __future__ import annotations

import argparse
import json
import signal
import sys
from pathlib import Path

from .models import CATALOG
from .runner import MAX_OUTPUT_TOKENS_PER_RESPONSE, run_contestant
from .stub_model import StubModel, load_script
from .task_io import (
    Config,
    ConfigError,
    load_task_dynamodb,
    load_task_file,
    prepare_workspace_local,
    prepare_workspace_s3,
)


class Terminated(SystemExit):
    """Raised on SIGTERM so the runner can still write result.json before exiting."""


def _on_sigterm(signum, frame):  # noqa: ARG001
    raise Terminated("terminated by SIGTERM")


def bedrock_model_factory(cfg: Config, task: dict):  # noqa: ARG001
    from botocore.config import Config as BotoConfig
    from strands.models import BedrockModel

    return BedrockModel(
        model_id=cfg.bedrock_id,
        region_name=cfg.region,
        max_tokens=MAX_OUTPUT_TOKENS_PER_RESPONSE,
        boto_client_config=BotoConfig(
            retries={"max_attempts": 5, "mode": "adaptive"}, read_timeout=300, connect_timeout=10
        ),
    )


def make_stub_factory(spec: str | None):
    def factory(cfg: Config, task: dict):  # noqa: ARG001
        return StubModel(load_script(spec), model_id=cfg.bedrock_id)

    return factory


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="arena_harness", description="LLM Arena contestant runner")
    p.add_argument("--local", action="store_true", help="read a task JSON file and write artifacts to a local dir")
    p.add_argument("--task-file", help="[local] task JSON file (SPEC §5 Task schema)")
    p.add_argument("--out-dir", default="./arena-out", help="[local] artifacts root (mirrors the S3 key layout)")
    p.add_argument(
        "--workspace-dir", help="[local] working directory to use as /workspace (default <out-dir>/workspace)"
    )
    p.add_argument("--workspace-zip", help="[local] zip to unpack into the workspace")
    p.add_argument("--workspace-src", help="[local] directory whose contents are copied into the workspace")
    p.add_argument(
        "--stub-model",
        nargs="?",
        const="default",
        default=None,
        metavar="SCRIPT.json",
        help="use the scripted stub model instead of Bedrock (optionally a JSON script file)",
    )
    p.add_argument("--match-id", default="m-local")
    p.add_argument("--side", default="red", choices=["red", "blue"])
    p.add_argument("--model-key", default="nova-2-lite")
    p.add_argument("--bedrock-id", default=None)
    return p.parse_args(argv)


def run_local(args: argparse.Namespace) -> dict:
    from .storage import LocalStorage

    if not args.task_file:
        raise ConfigError("--local requires --task-file")
    out = Path(args.out_dir).resolve()
    workspace = Path(args.workspace_dir).resolve() if args.workspace_dir else out / "workspace"
    bedrock_id = args.bedrock_id or CATALOG.get(args.model_key, {}).get("bedrock_id", "local-model")
    cfg = Config(
        match_id=args.match_id,
        side=args.side,
        model_key=args.model_key,
        bedrock_id=bedrock_id,
        task_id=Path(args.task_file).stem,
        artifacts_bucket="local",
        tasks_table="local",
        workspace=workspace,
    )
    factory = make_stub_factory(args.stub_model) if args.stub_model is not None else bedrock_model_factory
    return run_contestant(
        cfg,
        LocalStorage(out),
        load_task=lambda: load_task_file(args.task_file),
        prepare_workspace=lambda task: prepare_workspace_local(workspace, args.workspace_zip, args.workspace_src),
        model_factory=factory,
        snapshot_dir=out / ".workspace-initial",
    )


def run_cloud(env: dict[str, str] | None = None) -> dict:
    from .storage import S3Storage

    cfg = Config.from_env(env)
    storage = S3Storage(cfg.artifacts_bucket, region=cfg.region)
    return run_contestant(
        cfg,
        storage,
        load_task=lambda: load_task_dynamodb(cfg.tasks_table, cfg.task_id, cfg.region),
        prepare_workspace=lambda task: prepare_workspace_s3(
            cfg.workspace, cfg.artifacts_bucket, task.get("workspace_s3_key"), cfg.region
        ),
        model_factory=bedrock_model_factory,
    )


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    signal.signal(signal.SIGTERM, _on_sigterm)
    try:
        result = run_local(args) if args.local else run_cloud()
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - result.json could not be written
        print(f"fatal: could not write result.json: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"status": result["status"], "kpis": result["kpis"]}))
    return 0
