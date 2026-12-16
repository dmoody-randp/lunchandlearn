import csv
import subprocess
import sys
from pathlib import Path

import csvdedup
import pytest

ROOT = Path(__file__).resolve().parent.parent

SAMPLE = (
    "id,email,name\n"
    "1,a@x.com,Alice\n"
    "2,B@x.com,Bob\n"
    "3,a@x.com,Alice Again\n"
    "4, b@x.com ,Bobby\n"
    "5,c@x.com,\"Cara, Jr.\"\n"
)


def run(args, cwd):
    return subprocess.run(
        [sys.executable, str(ROOT / "csvdedup.py"), *args],
        cwd=cwd, capture_output=True, text=True, check=False,
    )


@pytest.fixture
def sample(tmp_path):
    p = tmp_path / "in.csv"
    p.write_text(SAMPLE)
    return p


def read(path):
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


def test_dedupe_keep_first():
    rows = [{"k": "a", "v": "1"}, {"k": "a", "v": "2"}, {"k": "b", "v": "3"}]
    assert csvdedup.dedupe(rows, ["k"]) == [rows[0], rows[2]]


def test_dedupe_keep_last_preserves_input_order():
    rows = [{"k": "a", "v": "1"}, {"k": "b", "v": "2"}, {"k": "a", "v": "3"}]
    assert csvdedup.dedupe(rows, ["k"], keep="last") == [rows[1], rows[2]]


def test_dedupe_multiple_keys():
    rows = [
        {"a": "1", "b": "x"}, {"a": "1", "b": "y"}, {"a": "1", "b": "x"},
    ]
    assert csvdedup.dedupe(rows, ["a", "b"]) == [rows[0], rows[1]]


def test_dedupe_rejects_unknown_keep():
    with pytest.raises(ValueError):
        csvdedup.dedupe([{"k": "a"}], ["k"], keep="bogus")


def test_dedupe_strips_whitespace_but_is_case_sensitive_by_default():
    rows = [{"k": " a "}, {"k": "a"}, {"k": "A"}]
    assert csvdedup.dedupe(rows, ["k"]) == [rows[0], rows[2]]


def test_dedupe_ignore_case():
    rows = [{"k": "a"}, {"k": "A "}]
    assert csvdedup.dedupe(rows, ["k"], ignore_case=True) == [rows[0]]


def test_cli_stdout_and_summary(sample, tmp_path):
    r = run([str(sample), "--key", "email"], tmp_path)
    assert r.returncode == 0
    out = list(csv.DictReader(r.stdout.splitlines()))
    assert [row["id"] for row in out] == ["1", "2", "4", "5"]
    assert "kept" in r.stderr and "dropped" in r.stderr


def test_cli_ignore_case_keep_first_to_file(sample, tmp_path):
    out_path = tmp_path / "out.csv"
    r = run([str(sample), "--key", "email", "--ignore-case", "--output", str(out_path)], tmp_path)
    assert r.returncode == 0, r.stderr
    rows = read(out_path)
    assert [row["id"] for row in rows] == ["1", "2", "5"]
    assert rows[2]["name"] == "Cara, Jr."  # quoting survives round trip
    assert rows[1]["email"] == "B@x.com"  # values untouched
    assert r.stdout == ""
    assert r.stderr.strip() == "kept 3, dropped 2"


def test_cli_multiple_keys_need_all_to_match(tmp_path):
    p = tmp_path / "multi.csv"
    p.write_text(
        "id,first,last\n"
        "1,Ann,Lee\n"
        "2,Ann,Kim\n"   # same first name, different last name -> kept
        "3,Bob,Lee\n"   # same last name, different first name -> kept
        "4,Ann,Lee\n"   # matches row 1 on both keys -> dropped
    )
    out_path = tmp_path / "o.csv"
    r = run([str(p), "--key", "first", "--key", "last", "--output", str(out_path)], tmp_path)
    assert r.returncode == 0, r.stderr
    assert [row["id"] for row in read(out_path)] == ["1", "2", "3"]
    assert r.stderr.strip() == "kept 3, dropped 1"


def test_cli_keep_last(sample, tmp_path):
    out_path = tmp_path / "out.csv"
    r = run([str(sample), "--key", "email", "--ignore-case", "--keep", "last",
             "--output", str(out_path)], tmp_path)
    assert r.returncode == 0, r.stderr
    assert [row["id"] for row in read(out_path)] == ["3", "4", "5"]


def test_cli_case_sensitive_default(sample, tmp_path):
    out_path = tmp_path / "out.csv"
    r = run([str(sample), "--key", "email", "--output", str(out_path)], tmp_path)
    assert r.returncode == 0, r.stderr
    # "B@x.com" != "b@x.com" when case-sensitive; " b@x.com " == "b@x.com" after strip
    assert [row["id"] for row in read(out_path)] == ["1", "2", "4", "5"]


def test_cli_header_only_input(tmp_path):
    p = tmp_path / "empty.csv"
    p.write_text("id,email\n")
    out_path = tmp_path / "o.csv"
    r = run([str(p), "--key", "email", "--output", str(out_path)], tmp_path)
    assert r.returncode == 0, r.stderr
    assert out_path.read_text().strip() == "id,email"
    assert r.stderr.strip() == "kept 0, dropped 0"


def test_cli_unknown_column_exits_2(sample, tmp_path):
    r = run([str(sample), "--key", "nope"], tmp_path)
    assert r.returncode == 2
    assert r.stdout == ""
    assert r.stderr.strip()


def test_cli_missing_file_exits_2(tmp_path):
    r = run([str(tmp_path / "missing.csv"), "--key", "x"], tmp_path)
    assert r.returncode == 2
    assert r.stdout == ""


def test_cli_no_key_exits_2(sample, tmp_path):
    r = run([str(sample)], tmp_path)
    assert r.returncode == 2
    assert r.stdout == ""


def test_main_returns_status(sample, tmp_path, capsys):
    assert csvdedup.main([str(sample), "--key", "email", "--output",
                          str(tmp_path / "o.csv")]) == 0
    assert csvdedup.main([str(sample), "--key", "zzz"]) == 2
