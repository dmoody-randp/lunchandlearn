# tasks-seed — LLM Arena seed task library (bolt B7)

Six demo-sized challenges that a capable model finishes in a few minutes. Task schema:
`specs/SPEC-llm-arena.md` §5. Ids are stable (`t-seed0001`..`t-seed0006`), `created_by` is `"seed"`.

| id | slug | type | difficulty | check |
|---|---|---|---|---|
| t-seed0001 | `paginate-off-by-one` | coding | easy | `pytest -q` |
| t-seed0002 | `csv-dedup-cli` | coding | medium | `pytest -q` |
| t-seed0003 | `refactor-order-summary` | coding | medium | `pytest -q` |
| t-seed0004 | `retry-flaky-client` | coding | medium | `pytest -q` |
| t-seed0005 | `incident-report-summary` | agentic | medium | none (rubric only) |
| t-seed0006 | `zero-downtime-migration-plan` | agentic | hard | none (rubric only) |

## Layout

```
<slug>/task.json      SPEC §5 task document
<slug>/workspace/     files zipped and unpacked into /workspace for the contestants
<slug>/solution/      reference solution (coding tasks only; NEVER uploaded) overlaid on workspace in tests
load_seed.py          zip + upload + put-item loader
tests/                pytest suite for the seed library
```

Coding workspaces are stdlib-only Python with a `pytest.ini` (`pythonpath = .`) so `pytest -q` works from
`/workspace`. Task 3 starts with passing *behaviour* tests, but its *structure* tests (helpers `parse_line`,
`line_discount`, short `summarize_orders`) fail until the refactor is done, so its check fails initially too.
The two agentic tasks ship only input documents; their `rubric` lists the facts and qualities the judge should look for.

## Loading

```bash
python tasks-seed/load_seed.py --dry-run                      # print actions, no AWS calls
python tasks-seed/load_seed.py --bucket llm-arena-artifacts-<account_id> \
    [--table llm-arena-tasks] [--region us-east-1]
```

For each task it uploads `s3://<bucket>/tasks/<task_id>/workspace.zip` and puts the item into the table.
It is idempotent: the zip is deterministic (sorted entries, fixed timestamps, `__pycache__` skipped), the
S3 key and item key are fixed, and an existing item's `created_at` is preserved. Needs `boto3` and credentials
(except with `--dry-run`).

## Tests

```bash
cd tasks-seed && python -m pytest -q
```

Checks every `task.json` against §5, runs each coding task's `check_command` in a temp copy of the initial
workspace (must fail) and again with `solution/` overlaid (must pass), and exercises the loader with a mocked boto3.

## Notes

* SPEC §2 says task ids are `t-<8 hex>`; the mandated seed ids (`t-seed0001`) are 8 alphanumerics, so the loader
  validates `t-<8 lowercase alphanumerics>`.
* Do not edit `tests/` inside a workspace as part of a solution — the rubrics penalise it.
