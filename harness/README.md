# LLM Arena — contestant harness (bolt B2)

One container per contestant. It runs a [Strands Agents](https://github.com/strands-agents/sdk-python) agent
on a Bedrock model against a task, **identically for every model** (same system prompt, same tools, same
limits), records KPIs, and uploads artifacts to S3 for the judge/UI. Contract: `specs/SPEC-llm-arena.md` §4, §5, §6, §8.

## Run modes

### Fargate (default)

`python -m arena_harness` (image ENTRYPOINT) reads:

| env | meaning |
|---|---|
| `MATCH_ID`, `SIDE` (`red`/`blue`), `MODEL_KEY`, `BEDROCK_ID` | contestant identity |
| `TASK_ID`, `TASKS_TABLE` | task is loaded from DynamoDB (`task_id` key) |
| `ARTIFACTS_BUCKET` | artifacts bucket |
| `AWS_REGION` | default `us-east-1` |
| `WORKSPACE_DIR` | optional override of `/workspace` (tests only) |

If `task.workspace_s3_key` is set the zip is downloaded from the artifacts bucket and unpacked into `/workspace`
(zip-slip protected); otherwise an empty `/workspace` is used. Exit code `0` whenever `result.json` was written
(even if `status` is `error`), `2` for missing/invalid env, `1` for any other fatal failure, typically `result.json` itself could not be written (stderr: `fatal: <ExceptionType>: <message>`).

### Local / stubbed (no AWS, no Bedrock)

```bash
python -m arena_harness --local --task-file task.json --out-dir ./arena-out --stub-model
# optional: --workspace-src DIR | --workspace-zip FILE.zip | --workspace-dir DIR
#           --match-id m-local --side red --model-key opus-5-5
#           --stub-model SCRIPT.json   (scripted turns, see arena_harness/stub_model.py)
```

Artifacts land under `<out-dir>/matches/<match_id>/<side>/…` — the same key layout as S3.
Without `--stub-model`, `--local` talks to real Bedrock using your ambient AWS credentials.

## What the agent gets

System prompt: `arena_harness/prompts.py` (limits are quoted to the model). User message: `task.prompt`.
Tools are exactly those implied by `task.tools`, all confined to `/workspace`:

| `task.tools` | Strands tools |
|---|---|
| `files` | `read_file(path, offset=0)`, `write_file(path, content)`, `list_dir(path=".")` |
| `shell` | `run_shell(command)` — `bash -c`, cwd `/workspace` |
| `python` | `run_python(code)` — `python -c`, cwd `/workspace` |

* File tools `realpath` every path; `..` traversal, absolute paths elsewhere and symlink escapes raise `PathEscapeError`
  (surfaced to the model as a tool error and counted in `tool_errors`).
* `run_shell`/`run_python`: 60 s per-call timeout (process group killed; also capped by the time left in the run),
  output truncated to 8 KB, scrubbed environment (no `AWS_*`/`ECS_*`/task env vars). **They are not a kernel jail** —
  the outer boundary is the non-root container user, the egress-only SG and the task role's scope.
  Zero or negative remaining run budget is an immediate timeout (nothing is started). A descendant that escaped the
  process group (`setsid`) and still holds the output pipe cannot hang the runner: after the kill the pipe is drained
  for at most 2 s and then abandoned.
* The harness marks itself non-dumpable at startup (`prctl(PR_SET_DUMPABLE, 0)`, Linux only, see Security notes), and
  `task.tools` must be a list of known groups (`files`, `shell`, `python`) — anything else is a `ConfigError`, recorded
  as a run error (`status=error`). This validation is new and stricter than before (previously unknown names were
  silently ignored and a string was iterated character by character).
* Non-zero exit codes are *not* tool errors (reported as `[exit code N]`); timeouts, bad paths and I/O errors are.

## Limits (`task.limits`, defaults 40 / 900 / 200000)

`Limits.from_task` clamps every value to `[1, hard max]` where the hard maxima mirror `LIMIT_BOUNDS` in
`backend/api/handler.py` (`max_turns` 200, `timeout_s` 3600, `max_tokens` 2,000,000). Missing, `null`, non-numeric,
boolean or non-positive values fall back to the default. This is defence-in-depth against the API's own validation
(which already rejects out-of-range values) and is a **behaviour change**: the harness used to trust whatever was
stored on the task. The watchdog timer and the asyncio backstop use the time *remaining* on the same clock as the
limit checks, so time spent loading the task/workspace counts against `timeout_s`.

Enforced with Strands hooks (`arena_harness/hooks.py`): once a limit trips, the next model call is cancelled
(`BeforeModelCallEvent.cancel`) and further tool calls are cancelled (`BeforeToolCallEvent.cancel_tool`).

| limit | semantics | status |
|---|---|---|
| `max_turns` | number of model invocations; the `max_turns+1`-th is never made | `turn_limit` |
| `timeout_s` | wall clock for the agent loop (a watchdog also sets the Strands `cancel_signal`; hard backstop at +30 s) | `timeout` |
| `max_tokens` | **cumulative input+output tokens** reported by Bedrock across the run (checked after every model call) | `token_limit` |

A model that gives its final answer on the call that crosses the token budget is still `finished`.
The per-response output cap sent to Bedrock is a fixed 8192 tokens for every model (`MAX_OUTPUT_TOKENS_PER_RESPONSE`).
Other failures (Bedrock/credential errors, exceptions) → `error` with `error` set. First limit to trip wins.

Bedrock reports usage only after the stream ends; the harness folds it into the KPIs at the next boundary
(before the next model/tool call) and once more when the run finishes.

## Artifacts (`s3://<ARTIFACTS_BUCKET>/matches/<match_id>/<side>/`)

* `progress.json` — `{"phase","started_at","turns","tool_calls","tokens","last_action","updated_at"}`, written at most every
  3 s plus forced writes at process start (before task load / workspace download / workspace snapshot / any model call, `phase` `starting`),
  at each model-call start, and at the end (`phase` `done`; the final `last_action` is `finished` or `stopped: <status>`).
  `phase` is `starting` → `running` → `done`; `last_action` is a meaningful step (`Loading task`, `Downloading workspace`,
  `Preparing workspace` (snapshotting the initial workspace), `Preparing model`, `Waiting for model…`,
  `Model responded (<tool names>)`, `Model error: <ExceptionType>`, or the last tool call). `tokens` = input+output so far.
* `transcript.jsonl` — one JSON event per line, `{"t": ISO-8601, "type": ..., ...}` (rewritten with progress while
  running, final copy at the end). String fields are truncated to 8 KB.
  * `model`: `turn`, `text`, `tool_uses` (names) — or `error` (+`traceback`) when the model call/run failed
  * `tool_call`: `tool`, `id`, `input`
  * `tool_result`: `tool`, `id`, `status` (`success`/`error`), `output`
  * `check`: `command`, `passed`, `output`
* `workspace.diff` — unified diff (`diff --git a/… b/…`) of the final workspace vs. the snapshot taken after the
  workspace was prepared; `__pycache__`/`.pytest_cache`/`.git` ignored; capped at 512 KB. Taken *before* the check runs.
* `result.json` — `ContestantResult` (SPEC §5), written **last**, always — including when task loading, workspace
  setup, the model, or SIGTERM interrupts the run. Writes are retried 3×.

KPIs: `turns`, `tool_calls` (executed calls), `tool_errors`, `input_tokens`/`output_tokens` (Bedrock usage),
`cost_usd` (catalog $/M prices in `arena_harness/models.py`, rounded to 6 dp; unknown `MODEL_KEY` → 0),
`wall_clock_s` (agent loop only), `files_changed` (added+modified+deleted vs. snapshot),
`check_passed`/`check_output` (`task.check_command` run via `bash -c` in `/workspace` after the agent stops, 300 s
timeout, output truncated to 4 KB, through the same scrubbed-env process runner as `run_shell`; both `null` when the
task has no check). The check also runs after
`error`/limit stops so partial work is still scored.

## Security notes / accepted demo risks

* **Credential isolation from the agent's shell.** The harness process holds the Fargate task-role credentials
  (`AWS_CONTAINER_CREDENTIALS_*`), and `run_shell`/`run_python` children run as the same uid. Two layers protect them:
  1. children (and the `check_command`) get a scrubbed environment — only `PATH HOME LANG LC_ALL TZ TERM USER`;
     any `AWS_*`/`ECS_*` key is dropped even if passed explicitly;
  2. at startup (`cli.main`, before any tool can run) the harness calls `prctl(PR_SET_DUMPABLE, 0)` via `ctypes`
     (`arena_harness/hardening.py`; Linux only, a no-op elsewhere), so `/proc/<harness pid>/environ` and
     `/proc/<harness pid>/mem` are root-owned and ptrace-protected and a same-uid child cannot read them.
* **`task.check_command` is untrusted code.** It runs through the same sandbox runner, scrubbed environment and
  non-dumpable parent as `run_shell` (tests cover both, including an end-to-end `python -m arena_harness` run).
* **Accepted demo risk — the task IAM role is broader than minimal** (S3 write on the artifacts bucket, Bedrock
  `InvokeModel` on `*`). The agent cannot read the credentials, but code running in the container still shares the
  network namespace and any other path to the role would carry that breadth. Task creators are trusted magic-link
  holders. Narrowing the role with a per-run STS session policy is future work.
* Local mode (`--local`) clears the workspace before seeding it (the default `<out-dir>/workspace`, or any
  `--workspace-dir` combined with `--workspace-zip`/`--workspace-src`) so re-runs are idempotent. A bare
  `--workspace-dir` is used as-is. Clearing `/`, `$HOME`, the current directory or one of its parents is refused.
* Workspace zips are limited to 200 MB *actually decompressed* (counted while copying, not from declared sizes) and
  absolute / `..` paths are rejected.

## Development

```bash
cd harness
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest        # no network, no AWS: uses a scripted StubModel and mocked boto3
ruff check . && ruff format --check .
docker build -t llm-arena-harness .    # python:3.12-slim, non-root user `arena`, git + pytest included
```

Tests cover tool sandboxing (path traversal, symlinks, timeouts, env scrubbing, `/proc` credential isolation),
limit enforcement and clamping (`turn_limit`/`token_limit`/`timeout`), KPI + cost math, artifact layout, zip guards,
real-SIGTERM handling, and "result.json is always written". The `/proc` tests are Linux-only and skip when run as root.

## Notes / contract observations

* `transcript.jsonl` event bodies are not specified beyond `type` in SPEC §5; field names above are this bolt's choice —
  consumers (API/frontend/judge) should read `type` and the fields listed here.
* The spec's `max_tokens` is interpreted as a cumulative input+output budget (see Limits).
