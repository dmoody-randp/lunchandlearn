"""Seed library tests: schema validity, solvability of coding tasks, loader behaviour."""
import importlib.util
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
# SPEC §5 task document keys, hard-coded on purpose (not derived from load_seed).
SPEC_SECTION_5_KEYS = {
    "task_id", "name", "type", "difficulty", "prompt", "tools", "check_command",
    "rubric", "workspace_s3_key", "limits", "created_at", "created_by",
}
# Intentionally fails at *collection* (its tests import RetryExhausted, which the initial
# client.py does not define), so pytest exits 2 (interrupted: collection error) not 1.
COLLECTION_FAILS_INITIALLY = {"retry-flaky-client"}


def ids(entries):
    return [e[0] for e in entries]


def test_six_tasks_with_stable_ids():
    assert sorted(e[1]["task_id"] for e in ENTRIES) == EXPECTED_IDS
    slugs = [e[0] for e in ENTRIES]
    assert slugs == sorted(slugs), "discovery is ordered by slug"
    assert len(CODING) == 4
    assert len(RUBRIC_ONLY) == 2
    assert all(e[1]["type"] == "agentic" for e in RUBRIC_ONLY)


@pytest.mark.parametrize("slug,task,workspace", ENTRIES, ids=ids(ENTRIES))
def test_task_json_matches_spec_section_5(slug, task, workspace):
    assert load_seed.validate_task(task) == []
    assert task["created_by"] == "seed"
    assert task["rubric"], "every seed task carries judge guidance"
    assert workspace.is_dir() and any(workspace.iterdir())
    assert set(task) == SPEC_SECTION_5_KEYS
    assert set(load_seed.REQUIRED_FIELDS) == SPEC_SECTION_5_KEYS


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
    detail = f"{slug}: initial workspace must FAIL its check\n{result.stdout}\n{result.stderr}"
    if slug in COLLECTION_FAILS_INITIALLY:
        # collection error (ImportError) -> pytest exit code 2 (or 1 on other pytest versions)
        assert result.returncode in (1, 2), detail
    else:
        # tests are collectable and some fail: exit code exactly 1 with "N failed" in the summary
        assert result.returncode == 1, detail
        assert " failed" in result.stdout, detail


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
    fake_boto3 = mock.Mock()
    with mock.patch.dict(sys.modules, {"boto3": fake_boto3}):
        assert load_seed.main(["--dry-run"]) == 0
    assert fake_boto3.client.call_count == 0
    assert fake_boto3.resource.call_count == 0
    assert fake_boto3.mock_calls == []
    out = capsys.readouterr().out
    for tid in EXPECTED_IDS:
        assert f"tasks/{tid}/workspace.zip" in out
        assert f"put item {tid}" in out


def test_bucket_required_without_dry_run(capsys):
    with pytest.raises(SystemExit) as info:
        load_seed.main([])
    assert info.value.code == 2
    assert "--bucket is required unless --dry-run" in capsys.readouterr().err


def test_load_uploads_and_puts_items_idempotently():
    n = len(ENTRIES)
    by_id = {t["task_id"]: t for _, t, _ in ENTRIES}
    existing_id = ENTRIES[0][1]["task_id"]
    rows = {existing_id: {"task_id": existing_id, "created_at": "2020-01-01T00:00:00Z"}}
    s3, table = mock.Mock(), mock.Mock()
    table.get_item.side_effect = lambda Key: ({"Item": rows[Key["task_id"]]}
                                              if Key["task_id"] in rows else {})
    table.put_item.side_effect = lambda Item: rows.__setitem__(Item["task_id"], Item)
    fake_boto3 = mock.Mock()
    fake_boto3.client.return_value = s3
    fake_boto3.resource.return_value.Table.return_value = table
    with mock.patch.dict(sys.modules, {"boto3": fake_boto3}):
        load_seed.load("bkt", "tbl", "us-east-1", dry_run=False, out=io.StringIO())
        first_run_items = [c.kwargs["Item"] for c in table.put_item.call_args_list]
        load_seed.load("bkt", "tbl", "us-east-1", dry_run=False, out=io.StringIO())
    assert s3.put_object.call_count == 2 * n
    assert table.put_item.call_count == 2 * n
    assert table.get_item.call_count == 2 * n
    calls = s3.put_object.call_args_list
    keys = [c.kwargs["Key"] for c in calls]
    assert keys[:n] == keys[n:]
    assert sorted(keys[:n]) == [f"tasks/{t}/workspace.zip" for t in EXPECTED_IDS]
    assert all(c.kwargs["Bucket"] == "bkt" for c in calls)
    # same bytes both runs -> re-upload is a no-op in effect
    bodies = [c.kwargs["Body"] for c in calls]
    assert bodies[:n] == bodies[n:]
    fake_boto3.resource.return_value.Table.assert_called_with("tbl")
    # created_at: an existing row keeps its stored value; new rows get task.json's value
    for item in first_run_items:
        expected = ("2020-01-01T00:00:00Z" if item["task_id"] == existing_id
                    else by_id[item["task_id"]]["created_at"])
        assert item["created_at"] == expected
        assert {k: v for k, v in item.items() if k != "created_at"} == {
            k: v for k, v in by_id[item["task_id"]].items() if k != "created_at"}
        json.dumps(item)  # serialisable
    # second run is a fixed point
    assert [c.kwargs["Item"] for c in table.put_item.call_args_list][n:] == first_run_items


def make_seed(tmp_path, docs):
    """Write ``{slug: task_doc}`` as a minimal seed tree and return its root."""
    for slug, doc in docs.items():
        (tmp_path / slug / "workspace").mkdir(parents=True)
        (tmp_path / slug / "workspace" / "f").write_text("1")
        (tmp_path / slug / "task.json").write_text(json.dumps(doc))
    return tmp_path


def test_invalid_task_is_rejected(tmp_path):
    seed = make_seed(tmp_path, {"x": {"task_id": "nope"}})
    with pytest.raises(SystemExit) as info:
        load_seed.load("b", "t", "r", True, seed_dir=seed, out=io.StringIO())
    assert "invalid task definitions" in str(info.value)
    assert '"x"' in str(info.value), "problems are keyed by slug"


@pytest.mark.parametrize("doc", [
    {}, [], "task", 7, None,
    {"name": "no id"},
    {"task_id": None},
    {"task_id": ["t-seed0001"], "type": [], "difficulty": {}, "tools": [[]]},
])
def test_malformed_documents_report_problems_without_crashing(tmp_path, doc):
    problems = load_seed.validate_task(doc)
    assert problems and all(isinstance(p, str) for p in problems)
    seed = make_seed(tmp_path, {"bad": doc})
    with pytest.raises(SystemExit) as info:
        load_seed.load("b", "t", "r", True, seed_dir=seed, out=io.StringIO())
    assert "invalid task definitions" in str(info.value)


def test_missing_task_id_reports_missing_field(tmp_path):
    doc = {k: v for k, v in ENTRIES[0][1].items() if k != "task_id"}
    assert "missing field: task_id" in load_seed.validate_task(doc)
    seed = make_seed(tmp_path, {"noid": doc})
    with pytest.raises(SystemExit) as info:
        load_seed.load("b", "t", "r", True, seed_dir=seed, out=io.StringIO())
    assert "missing field: task_id" in str(info.value)


def test_unparseable_json_is_a_clean_error(tmp_path):
    seed = make_seed(tmp_path, {"x": {}})
    (seed / "x" / "task.json").write_text("{not json")
    with pytest.raises(SystemExit) as info:
        load_seed.discover(seed)
    assert "x/task.json" in str(info.value)


def test_missing_workspace_is_rejected(tmp_path):
    seed = make_seed(tmp_path, {"x": ENTRIES[0][1]})
    shutil.rmtree(seed / "x" / "workspace")
    with pytest.raises(SystemExit) as info:
        load_seed.load("b", "t", "r", True, seed_dir=seed, out=io.StringIO())
    assert "missing workspace" in str(info.value)


def test_duplicate_task_id_is_rejected(tmp_path):
    seed = tmp_path / "seed"
    shutil.copytree(SEED, seed, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    first_id = ENTRIES[0][1]["task_id"]
    victim = seed / ENTRIES[1][0] / "task.json"
    doc = json.loads(victim.read_text())
    doc["task_id"] = first_id
    doc["workspace_s3_key"] = f"tasks/{first_id}/workspace.zip"  # keep the doc itself valid
    victim.write_text(json.dumps(doc))
    assert load_seed.validate_task(doc) == []
    with pytest.raises(SystemExit) as info:
        load_seed.load("b", "t", "r", True, seed_dir=seed, out=io.StringIO())
    assert "duplicate" in str(info.value)
    assert first_id in str(info.value)


def test_symlinks_are_not_zipped(tmp_path):
    outside = tmp_path / "secret.txt"
    outside.write_text("top secret")
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    (outside_dir / "inner.txt").write_text("inner")
    ws = tmp_path / "w"
    ws.mkdir()
    (ws / "a.py").write_text("x = 1\n")
    (ws / "link.txt").symlink_to(outside)
    (ws / "linkdir").symlink_to(outside_dir, target_is_directory=True)
    (ws / "inside_link.py").symlink_to(ws / "a.py")
    assert [p.as_posix() for p in load_seed.iter_files(ws)] == ["a.py"]
    names = zipfile.ZipFile(io.BytesIO(load_seed.build_zip(ws))).namelist()
    assert names == ["a.py"]
    assert b"top secret" not in load_seed.build_zip(ws)


def test_real_workspaces_contain_no_symlinks():
    for _, _, workspace in ENTRIES:
        assert not [p for p in workspace.rglob("*") if p.is_symlink()]


NEGATIVE_MUTATIONS = [
    ("type", "type", "chat"),
    ("type", "type", ["coding"]),
    ("difficulty", "difficulty", "impossible"),
    ("difficulty", "difficulty", None),
    ("task_id", "task_id", "seed0001"),
    ("task_id", "task_id", "t-short"),
    ("task_id", "task_id", "t-SEED0001"),
    ("task_id", "task_id", 12345),
    ("name", "name", "  "),
    ("prompt", "prompt", ""),
    ("tools", "tools", []),
    ("tools", "tools", ["files", "browser"]),
    ("tools", "tools", "files"),
    ("tools", "tools", [["files"]]),
    ("check_command", "check_command", ""),
    ("check_command", "check_command", "   "),
    ("check_command", "check_command", 42),
    ("check_command", "check_command", ["pytest"]),
    ("rubric", "rubric", 5),
    ("rubric", "rubric", ["a"]),
    ("workspace_s3_key", "workspace_s3_key", "tasks/t-other000/workspace.zip"),
    ("workspace_s3_key", "workspace_s3_key", None),
    ("limits", "limits", None),
    ("limits", "limits", {"max_turns": 1, "timeout_s": 1}),
    ("limits", "limits", {"max_turns": 1, "timeout_s": 1, "max_tokens": 1, "extra": 1}),
    ("limits", "limits", {"max_turns": 0, "timeout_s": 60, "max_tokens": 100}),
    ("limits", "limits", {"max_turns": -3, "timeout_s": 60, "max_tokens": 100}),
    ("limits", "limits", {"max_turns": 5, "timeout_s": "60", "max_tokens": 100}),
    ("limits", "limits", {"max_turns": 5, "timeout_s": 60.5, "max_tokens": 100}),
    ("limits", "limits", {"max_turns": True, "timeout_s": 60, "max_tokens": 100}),
    ("created_by", "created_by", "someone"),
    ("created_by", "created_by", None),
]


@pytest.mark.parametrize("field,key,value", NEGATIVE_MUTATIONS,
                         ids=[f"{f}={v!r}" for f, _, v in NEGATIVE_MUTATIONS])
def test_validate_task_rejects_mutated_field(field, key, value):
    doc = json.loads(json.dumps(ENTRIES[0][1]))
    assert load_seed.validate_task(doc) == []
    doc[key] = value
    problems = load_seed.validate_task(doc)
    assert problems, f"{field}={value!r} must be rejected"
    assert any(field in p for p in problems), problems


@pytest.mark.parametrize("field", sorted(SPEC_SECTION_5_KEYS))
def test_validate_task_rejects_missing_field(field):
    doc = json.loads(json.dumps(ENTRIES[0][1]))
    del doc[field]
    assert load_seed.validate_task(doc) == [f"missing field: {field}"]


def solution_module(slug, filename):
    path = SEED / slug / "solution" / filename
    spec = importlib.util.spec_from_file_location(f"_solution_{slug.replace('-', '_')}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_csv_solution_rejects_rows_with_extra_fields(tmp_path):
    mod = solution_module("csv-dedup-cli", "csvdedup.py")
    src = tmp_path / "in.csv"
    src.write_text("id,email\n1,a@x.com\n2,b@x.com,surplus\n")
    out = tmp_path / "out.csv"
    for extra in ([], ["--output", str(out)]):
        proc = subprocess.run(
            [sys.executable, str(mod.__file__), str(src), "--key", "email", *extra],
            capture_output=True, text=True, check=False, cwd=tmp_path)
        assert proc.returncode == 2
        assert proc.stdout == ""
        assert "more fields than the header" in proc.stderr
        assert not out.exists(), "nothing is written when the input is rejected"


def test_csv_solution_unwritable_output_exits_2(tmp_path, capsys):
    mod = solution_module("csv-dedup-cli", "csvdedup.py")
    src = tmp_path / "in.csv"
    src.write_text("id,email\n1,a@x.com\n")
    target = tmp_path / "no_such_dir" / "out.csv"
    assert mod.main([str(src), "--key", "email", "--output", str(target)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert f"cannot write {target}:" in captured.err
    assert "Traceback" not in captured.err


@pytest.mark.parametrize("attempts", [0, -1])
def test_retry_solution_rejects_bad_max_attempts(attempts):
    mod = solution_module("retry-flaky-client", "client.py")
    with pytest.raises(ValueError):
        mod.ApiClient(lambda path: "ok", max_attempts=attempts)
    assert mod.ApiClient(lambda path: "ok", max_attempts=1).fetch("/x") == "ok"


def test_refactor_solution_empty_input_returns_float_zeros():
    mod = solution_module("refactor-order-summary", "orders.py")
    for lines in ([], ["# only a comment", ""], ["bad line"]):
        r = mod.summarize_orders(lines)
        for key in ("subtotal", "discount", "tax", "total"):
            assert r[key] == 0.0 and isinstance(r[key], float), (lines, key, r[key])
