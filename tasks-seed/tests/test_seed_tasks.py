"""Seed library tests: schema validity, solvability of coding tasks, loader behaviour."""
import io
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from unittest import mock

import pytest

SEED = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SEED))
import load_seed

ENTRIES = load_seed.discover(SEED)
CODING = [e for e in ENTRIES if e[1]["type"] == "coding"]
RUBRIC_ONLY = [e for e in ENTRIES if e[1]["check_command"] is None]
EXPECTED_IDS = [f"t-seed{n:04d}" for n in range(1, 7)]


def ids(entries):
    return [e[0] for e in entries]


def test_six_tasks_with_stable_ids():
    assert [e[1]["task_id"] for e in ENTRIES] == EXPECTED_IDS
    assert len(CODING) == 4
    assert len(RUBRIC_ONLY) == 2
    assert all(e[1]["type"] == "agentic" for e in RUBRIC_ONLY)


@pytest.mark.parametrize("slug,task,workspace", ENTRIES, ids=ids(ENTRIES))
def test_task_json_matches_spec_section_5(slug, task, workspace):
    assert load_seed.validate_task(task) == []
    assert task["created_by"] == "seed"
    assert task["rubric"], "every seed task carries judge guidance"
    assert workspace.is_dir() and any(workspace.iterdir())
    # no unknown keys beyond SPEC §5
    assert set(task) == set(load_seed.REQUIRED_FIELDS)


@pytest.mark.parametrize("slug,task,workspace", RUBRIC_ONLY, ids=ids(RUBRIC_ONLY))
def test_rubric_only_tasks_have_inputs_and_no_check(slug, task, workspace):
    assert task["check_command"] is None
    assert not (workspace.parent / "solution").exists()
    assert len(task["rubric"]) > 400
    assert sum(1 for _ in load_seed.iter_files(workspace)) >= 2


def run_check(task, workdir):
    env = dict(os.environ)
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("PYTHONPATH", None)
    return subprocess.run(task["check_command"], shell=True, cwd=workdir, env=env, check=False,
                          capture_output=True, text=True, timeout=120)


@pytest.fixture
def initial_workspace(request, tmp_path):
    workspace = request.getfixturevalue("workspace")
    dest = tmp_path / "ws"
    shutil.copytree(workspace, dest)
    return dest


@pytest.mark.parametrize("slug,task,workspace", CODING, ids=ids(CODING))
def test_check_fails_on_initial_workspace(slug, task, workspace, initial_workspace):
    result = run_check(task, initial_workspace)
    assert result.returncode != 0, f"{slug}: initial workspace must FAIL its check\n{result.stdout}"


@pytest.mark.parametrize("slug,task,workspace", CODING, ids=ids(CODING))
def test_check_passes_with_solution_overlaid(slug, task, workspace, initial_workspace):
    solution = workspace.parent / "solution"
    assert solution.is_dir() and any(solution.iterdir()), f"{slug}: missing solution/"
    shutil.copytree(solution, initial_workspace, dirs_exist_ok=True)
    result = run_check(task, initial_workspace)
    assert result.returncode == 0, f"{slug}: solution must PASS\n{result.stdout}\n{result.stderr}"


@pytest.mark.parametrize("slug,task,workspace", CODING, ids=ids(CODING))
def test_solution_does_not_touch_tests(slug, task, workspace):
    solution = workspace.parent / "solution"
    rels = [p.relative_to(solution) for p in solution.rglob("*") if p.is_file()]
    assert rels and not any("tests" in r.parts or r.name.startswith("test_") for r in rels)


def test_zip_is_deterministic_and_excludes_junk(tmp_path):
    ws = tmp_path / "w"
    (ws / "tests").mkdir(parents=True)
    (ws / "a.py").write_text("x = 1\n")
    (ws / "tests" / "t.py").write_text("y = 2\n")
    (ws / "__pycache__").mkdir()
    (ws / "__pycache__" / "a.cpython-312.pyc").write_bytes(b"junk")
    first, second = load_seed.build_zip(ws), load_seed.build_zip(ws)
    assert first == second
    assert sorted(zipfile.ZipFile(io.BytesIO(first)).namelist()) == ["a.py", "tests/t.py"]


@pytest.mark.parametrize("slug,task,workspace", ENTRIES, ids=ids(ENTRIES))
def test_real_workspace_zip_excludes_solution(slug, task, workspace):
    names = zipfile.ZipFile(io.BytesIO(load_seed.build_zip(workspace))).namelist()
    assert names and not any(n.startswith("solution") for n in names)


def test_dry_run_makes_no_aws_calls(capsys):
    with mock.patch.dict(sys.modules, {"boto3": mock.Mock(side_effect=AssertionError)}):
        assert load_seed.main(["--dry-run"]) == 0
    out = capsys.readouterr().out
    for tid in EXPECTED_IDS:
        assert f"tasks/{tid}/workspace.zip" in out
        assert f"put item {tid}" in out


def test_bucket_required_without_dry_run():
    with pytest.raises(SystemExit):
        load_seed.main([])


def test_load_uploads_and_puts_items_idempotently():
    s3, table = mock.Mock(), mock.Mock()
    table.get_item.side_effect = [{"Item": {"created_at": "2020-01-01T00:00:00Z"}}] + [{}] * 11
    fake_boto3 = mock.Mock()
    fake_boto3.client.return_value = s3
    fake_boto3.resource.return_value.Table.return_value = table
    with mock.patch.dict(sys.modules, {"boto3": fake_boto3}):
        load_seed.load("bkt", "tbl", "us-east-1", dry_run=False, out=io.StringIO())
        load_seed.load("bkt", "tbl", "us-east-1", dry_run=False, out=io.StringIO())
    assert s3.put_object.call_count == 12
    keys = [c.kwargs["Key"] for c in s3.put_object.call_args_list[:6]]
    assert keys == [f"tasks/{t}/workspace.zip" for t in EXPECTED_IDS]
    # same bytes both runs -> re-upload is a no-op in effect
    bodies = [c.kwargs["Body"] for c in s3.put_object.call_args_list]
    assert bodies[:6] == bodies[6:]
    fake_boto3.resource.return_value.Table.assert_called_with("tbl")
    first_item = table.put_item.call_args_list[0].kwargs["Item"]
    assert first_item["created_at"] == "2020-01-01T00:00:00Z"  # existing value preserved
    assert first_item["task_id"] == "t-seed0001"
    json.dumps(first_item)  # serialisable


def test_invalid_task_is_rejected(tmp_path):
    bad = tmp_path / "x"
    (bad / "workspace").mkdir(parents=True)
    (bad / "workspace" / "f").write_text("1")
    (bad / "task.json").write_text(json.dumps({"task_id": "nope"}))
    with pytest.raises(SystemExit):
        load_seed.load("b", "t", "r", True, seed_dir=tmp_path, out=io.StringIO())
