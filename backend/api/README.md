# backend/api — `llm-arena-api` Lambda

Single Lambda (Python 3.12, **stdlib + boto3 only**) behind the `llm-arena-api` HTTP
API (payload format 2.0). Implements every SPEC §8 route **except**
`POST /api/auth/redeem`, which is served by `llm-arena-auth-redeem` (auth bolt).

Shared helpers live in `backend/common/` (`models.py` catalog, `ids.py`, `responses.py`,
`ddb.py`, `jsonlog.py`). Terraform packages `backend/api/*.py` at the zip root and
`backend/common/*.py` under `common/`, so the Lambda handler is `handler.lambda_handler`.

## Routes

| Route | Notes |
|---|---|
| `GET /api/health` | `{"ok": true}`, unauthenticated |
| `GET /api/models` | JSON **array**: catalog (§4) + `elo`, `wins`, `losses`, `draws`, `matches`, `win_pct`, `updated_at`. No rating row → elo 1500 |
| `GET /api/tasks`, `GET /api/tasks/{task_id}` | array (oldest first) / one task; 404 if unknown |
| `POST /api/tasks` | requires `name`, `type` (coding\|agentic), `difficulty` (easy\|medium\|hard), `prompt`, `tools` (non-empty subset of files/shell/python). Optional `check_command`, `rubric`, `limits` (`max_turns`, `timeout_s`, `max_tokens`; defaults 40/900/200000), `workspace_files` `{path: text}` (≤ 200 KB of paths+contents, relative paths only) which is zipped to `s3://<artifacts>/tasks/<task_id>/workspace.zip`. Returns 201 + the task |
| `POST /api/matches` | `{task_id, red, blue, judge_model_key?, judge_mode?}`. 400 if red == blue, a model key is unknown, `judge_mode` invalid or the task does not exist. Writes the match (`queued`, `gsi_pk` = `MATCH`), calls `states:StartExecution` on `llm-arena-match` with `{"match_id": ...}` (execution name = match id), stores `execution_arn`. If StartExecution fails the match is marked `failed` and 500 is returned. 201 + match |
| `GET /api/matches` | array, latest 50 by `created_at` desc (GSI `by_created`). List items omit `verdict.raw_judgements` and `results.*.final_answer/check_output` to keep the payload small; the detail route returns everything |
| `GET /api/matches/{match_id}` | match; when `status == "running"` adds `progress: {red, blue}` from `matches/<id>/<side>/progress.json` (`null` for a side that has not written one) |
| `GET /api/matches/{match_id}/transcript/{side}` | array of the last 500 events of `transcript.jsonl` (empty array if not written yet; unparseable lines become `{"type":"raw","line":...}`) |
| `GET /api/leaderboard` | array of all catalog models sorted by elo desc (ties by key) with `win_pct` (0–100) |

Errors are `{"error": "<message>"}` with 400/404/500. All responses carry
`Access-Control-Allow-Origin: *`.

## Configuration (environment)

`TASKS_TABLE`, `MATCHES_TABLE`, `RATINGS_TABLE` (default `llm-arena-*`),
`ARTIFACTS_BUCKET`, `STATE_MACHINE_ARN` — all set by `infra/api`.

## Tests

```
pip install boto3 pytest
python -m pytest backend/api -q
```

No network or AWS credentials needed: DynamoDB and S3 are in-memory fakes
(`tests/conftest.py`), Step Functions uses a real boto3 client under
`botocore.stub.Stubber` so `StartExecution` parameters are validated against the
service model.

## Security notes / accepted demo risks

This is a demo deployment. The following are known and accepted; revisit before production.

* **No per-user quotas or caps** on match or task creation beyond the API Gateway stage throttling (burst 20 / rate 10 per second, stricter on `POST /api/auth/redeem`). Add quotas before production.
* **CORS is `*`.** Authentication is header-based (`Authorization` bearer), with no cookies, so cross-origin requests carry no ambient credentials.
* **Authorizer cache is 300 s**, so revoking a session can take up to 5 minutes to take effect.
* **`GET /api/tasks` is unpaginated** (full table scan returned in one response).
* **`check_command` is stored as free text** and is executed inside the harness container. Credentials are scrubbed from the tool environment, but the task role still exists in the container. See the harness README for details.
