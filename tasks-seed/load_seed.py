#!/usr/bin/env python3
"""Load the seed tasks into LLM Arena.

For every ``tasks-seed/<slug>/task.json`` this script

1. zips ``<slug>/workspace/`` (deterministically; ``solution/`` is never uploaded),
2. uploads it to ``s3://<bucket>/<workspace_s3_key>`` (``tasks/<task_id>/workspace.zip``),
3. puts the task item into the DynamoDB tasks table.

It is idempotent: re-running overwrites the same S3 key with byte-identical content and
rewrites the same item (an existing item's ``created_at`` is preserved).

    python load_seed.py --bucket llm-arena-artifacts-123456789012 --table llm-arena-tasks
    python load_seed.py --dry-run          # no AWS calls at all
"""
import argparse
import hashlib
import io
import json
import sys
import zipfile
from pathlib import Path

SEED_DIR = Path(__file__).resolve().parent
DEFAULT_TABLE = "llm-arena-tasks"
DEFAULT_REGION = "us-east-1"
SKIP_DIRS = {"__pycache__", ".pytest_cache", ".git"}
SKIP_SUFFIXES = {".pyc", ".pyo"}
ZIP_EPOCH = (2026, 1, 1, 0, 0, 0)

REQUIRED_FIELDS = (
    "task_id", "name", "type", "difficulty", "prompt", "tools", "check_command",
    "rubric", "workspace_s3_key", "limits", "created_at", "created_by",
)
TYPES = {"coding", "agentic"}
DIFFICULTIES = {"easy", "medium", "hard"}
TOOLS = {"files", "shell", "python"}
LIMIT_KEYS = ("max_turns", "timeout_s", "max_tokens")


def iter_files(root: Path):
    """Yield workspace files (sorted, junk excluded) as paths relative to ``root``."""
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if not path.is_file():
            continue
        if SKIP_DIRS & set(rel.parts) or path.suffix in SKIP_SUFFIXES:
            continue
        yield rel


def build_zip(root: Path) -> bytes:
    """Deterministic zip of a workspace directory (same input -> same bytes)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel in iter_files(root):
            info = zipfile.ZipInfo(rel.as_posix(), date_time=ZIP_EPOCH)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, (root / rel).read_bytes())
    return buf.getvalue()


def validate_task(task: dict) -> list:
    """Return a list of problems with a task document (SPEC §5); empty if valid."""
    problems = [f"missing field: {f}" for f in REQUIRED_FIELDS if f not in task]
    if problems:
        return problems
    tid = task["task_id"]
    # SPEC §2 says t-<8 hex>, but the mandated seed ids (t-seed0001..) are 8 lowercase
    # alphanumerics, so the check accepts t-<8 [0-9a-z]>.
    if not (isinstance(tid, str) and len(tid) == 10 and tid.startswith("t-")
            and all(c in "0123456789abcdefghijklmnopqrstuvwxyz" for c in tid[2:])):
        problems.append(f"task_id must look like t-<8 chars>: {tid!r}")
    if task["type"] not in TYPES:
        problems.append(f"bad type: {task['type']!r}")
    if task["difficulty"] not in DIFFICULTIES:
        problems.append(f"bad difficulty: {task['difficulty']!r}")
    for field in ("name", "prompt"):
        if not (isinstance(task[field], str) and task[field].strip()):
            problems.append(f"{field} must be a non-empty string")
    tools = task["tools"]
    if not (isinstance(tools, list) and tools and set(tools) <= TOOLS):
        problems.append(f"tools must be a non-empty subset of {sorted(TOOLS)}: {tools!r}")
    if task["check_command"] is not None and not (
            isinstance(task["check_command"], str) and task["check_command"].strip()):
        problems.append("check_command must be null or a non-empty string")
    if task["rubric"] is not None and not isinstance(task["rubric"], str):
        problems.append("rubric must be null or a string")
    if task["workspace_s3_key"] != f"tasks/{tid}/workspace.zip":
        problems.append(f"workspace_s3_key must be tasks/{tid}/workspace.zip")
    limits = task["limits"]
    if not (isinstance(limits, dict) and set(limits) == set(LIMIT_KEYS)
            and all(isinstance(limits[k], int) and limits[k] > 0 for k in LIMIT_KEYS)):
        problems.append(f"limits must have positive int {LIMIT_KEYS}: {limits!r}")
    if task["created_by"] != "seed":
        problems.append("created_by must be 'seed'")
    return problems


def discover(seed_dir: Path = SEED_DIR):
    """Return ``[(slug, task_dict, workspace_dir)]`` sorted by task_id."""
    found = []
    for task_file in sorted(seed_dir.glob("*/task.json")):
        task = json.loads(task_file.read_text())
        found.append((task_file.parent.name, task, task_file.parent / "workspace"))
    return sorted(found, key=lambda x: x[1]["task_id"])


def load(bucket, table_name, region, dry_run, seed_dir: Path = SEED_DIR, out=None):
    out = out or sys.stdout
    entries = discover(seed_dir)
    bad = {t["task_id"]: validate_task(t) for _, t, _ in entries if validate_task(t)}
    if bad:
        raise SystemExit(f"invalid task definitions: {json.dumps(bad, indent=2)}")
    ids = [t["task_id"] for _, t, _ in entries]
    if len(set(ids)) != len(ids):
        raise SystemExit(f"duplicate task_id in seed set: {ids}")

    s3 = table = None
    if not dry_run:
        import boto3  # imported lazily so --dry-run needs no AWS libraries/credentials
        s3 = boto3.client("s3", region_name=region)
        table = boto3.resource("dynamodb", region_name=region).Table(table_name)

    prefix = "[dry-run] would" if dry_run else "[load]"
    for slug, task, workspace in entries:
        data = build_zip(workspace)
        key = task["workspace_s3_key"]
        n_files = sum(1 for _ in iter_files(workspace))
        sha = hashlib.sha256(data).hexdigest()[:12]
        print(f"{prefix} upload s3://{bucket}/{key} "
              f"({len(data)} bytes, {n_files} files, sha256={sha}) <- {slug}/workspace/", file=out)
        item = dict(task)
        if not dry_run:
            s3.put_object(Bucket=bucket, Key=key, Body=data, ContentType="application/zip")
            existing = table.get_item(Key={"task_id": task["task_id"]}).get("Item")
            if existing and existing.get("created_at"):
                item["created_at"] = existing["created_at"]
        print(f"{prefix} put item {task['task_id']} into {table_name} "
              f"[{task['type']}/{task['difficulty']}] {task['name']!r} "
              f"check_command={task['check_command']!r}", file=out)
        if not dry_run:
            table.put_item(Item=item)
    print(f"{prefix} {'process' if dry_run else 'done:'} {len(entries)} tasks "
          f"(bucket={bucket}, table={table_name}, region={region})", file=out)
    return len(entries)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--bucket", help="artifacts bucket, e.g. llm-arena-artifacts-<account_id>")
    p.add_argument("--table", default=DEFAULT_TABLE)
    p.add_argument("--region", default=DEFAULT_REGION)
    p.add_argument("--dry-run", action="store_true", help="print actions, make no AWS calls")
    args = p.parse_args(argv)
    if not args.bucket and not args.dry_run:
        p.error("--bucket is required unless --dry-run")
    load(args.bucket or "<artifacts-bucket>", args.table, args.region, args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
