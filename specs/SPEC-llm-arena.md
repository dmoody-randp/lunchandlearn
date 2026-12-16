# SPEC: LLM Arena — head-to-head Bedrock model competition platform

Status: LOCKED (v1, demo). Owner: Yoda (PM). Implementers: Grogu.
Operator decisions (2026-12-16, David Moody): full platform (task library, run history,
leaderboard, UI); tasks picked from a dropdown, users can add new tasks; Bedrock-only
contestants; Strands Agents SDK harness; hard KPIs + LLM judge (blinded,
position-randomized, configurable judge model); Terraform; this repo; access via magic link.

This document is the CONTRACT that lets bolts be built in parallel. If you
are an implementer: build ONLY the directories your bolt owns (see §11), and
conform exactly to the names, schemas and APIs below. If the contract is
genuinely wrong, note it in your summary instead of silently diverging.

## 1. Repo layout

```
specs/                     this spec
infra/foundation/          Terraform: VPC, DynamoDB, S3, ECR, ECS cluster, IAM, SSM params
infra/auth/                Terraform: magic-link secret + authorizer Lambda
infra/orchestration/       Terraform: Step Functions + match Lambdas + ECS task definition
infra/api/                 Terraform: API Gateway HTTP API + API Lambdas
infra/web/                 Terraform: S3 site bucket + CloudFront (UI + /api proxy)
harness/                   Strands contestant runner (Python 3.12) + Dockerfile
backend/common/            tiny shared helpers (owned by api bolt; others may copy, not import)
backend/api/               API Lambda handlers
backend/auth/              magic-link + authorizer Lambdas, mint script
backend/orchestrator/      prepare_match, collect_kpis, update_elo, finalize Lambdas
backend/judge/             judge Lambda + scoring + elo math
tasks-seed/                seed task definitions + workspace fixtures + seed loader script
frontend/                  React (Vite) app; frontend/mock-reference/ is the approved look
scripts/                   deploy.sh, smoke tests
```

## 2. Global conventions

- AWS region `us-east-1`. Name prefix `llm-arena` (variable `prefix`, default `llm-arena`).
- Every Terraform stack: `terraform >= 1.6`, `hashicorp/aws ~> 5.0`, S3 backend
  `bucket = "llm-arena-tfstate-<account_id>"`, `key = "<stack>/terraform.tfstate"`,
  `use_lockfile = true`. Backend config is passed via `-backend-config` in
  `scripts/deploy.sh`; stacks declare an empty `backend "s3" {}`.
- Cross-stack wiring is by DETERMINISTIC NAMES (below) and data sources, or SSM
  parameters under `/llm-arena/*`. No `terraform_remote_state`.
- Lambdas: Python 3.12, **stdlib + boto3 only** (no third-party deps), packaged with
  `archive_file` from source dirs. Handler logs JSON lines.
- Tags on everything: `project = "llm-arena"`.
- Time: ISO-8601 UTC strings. IDs: `t-<8 hex>` tasks, `m-<12 hex>` matches.

## 3. Deterministic resource names

| Resource | Name |
|---|---|
| DynamoDB tasks | `llm-arena-tasks` (PK `task_id` S) |
| DynamoDB matches | `llm-arena-matches` (PK `match_id` S; GSI `by_created` PK `gsi_pk` S (always "MATCH"), SK `created_at` S) |
| DynamoDB ratings | `llm-arena-ratings` (PK `model_key` S) |
| DynamoDB magic tokens | `llm-arena-auth-tokens` (PK `token_hash` S, TTL attr `expires_at_epoch`) |
| S3 artifacts | `llm-arena-artifacts-<account_id>` |
| S3 web | `llm-arena-web-<account_id>` |
| ECR | `llm-arena-harness` |
| ECS cluster | `llm-arena` |
| ECS task def family | `llm-arena-contestant` (container name `contestant`) |
| Step Functions | `llm-arena-match` |
| Lambdas | `llm-arena-api`, `llm-arena-authorizer`, `llm-arena-auth-redeem`, `llm-arena-prepare-match`, `llm-arena-collect-kpis`, `llm-arena-judge`, `llm-arena-update-elo`, `llm-arena-finalize` |
| Secret (HMAC for sessions) | Secrets Manager `llm-arena/session-hmac` |
| HTTP API | `llm-arena-api` |
| SSM params | `/llm-arena/vpc_id`, `/llm-arena/subnet_ids` (StringList), `/llm-arena/contestant_sg_id`, `/llm-arena/api_endpoint`, `/llm-arena/web_url` |

Foundation creates: VPC (2 public subnets, IGW, no NAT — Fargate tasks get public IPs),
contestant security group (egress-only 443), all DynamoDB tables (on-demand, PITR off),
both S3 buckets (block public access, SSE-S3), ECR repo (scan on push), ECS cluster,
IAM roles `llm-arena-contestant-task` (bedrock:InvokeModel*/Converse* on `*`, S3 rw on
artifacts bucket, DynamoDB read tasks) and `llm-arena-contestant-exec` (standard ECS exec),
CloudWatch log group `/llm-arena/contestant` (14d), and the SSM params above.
Lambda roles are created by the stack that owns the Lambda.

## 4. Model catalog (static, in `backend/common/models.py`; copied where needed)

| model_key | display | bedrock_id (use inference profile) | $/M in | $/M out |
|---|---|---|---|---|
| ergo | Amazon Ergo-1.0 | `us.amazon.ergo-1.0` | 1.00 | 3.00 |
| opus-5-5 | Claude Opus 5.5 | `us.anthropic.claude-opus-5-5` | 15.00 | 75.00 |
| sonnet-5-5 | Claude Sonnet 5.5 | `us.anthropic.claude-sonnet-5-5` | 3.00 | 15.00 |
| haiku-5-5 | Claude Haiku 5.5 | `us.anthropic.claude-haiku-5-5` | 1.00 | 5.00 |
| nova-pro | Amazon Nova Pro | `us.amazon.nova-pro-v1:0` | 0.80 | 3.20 |
| nova-2-lite | Amazon Nova 2 Lite | `us.amazon.nova-2-lite-v1:0` | 0.30 | 2.50 |

Prices are demo estimates for the KPI cost column. Default judge: `opus-5-5`.

## 5. Data schemas

### Task (`llm-arena-tasks`)
```json
{"task_id":"t-1a2b3c4d","name":"Fix the failing pagination test","type":"coding|agentic",
 "difficulty":"easy|medium|hard","prompt":"<text given to both models>",
 "tools":["files","shell","python"],
 "check_command":"pytest -q" ,           // optional; null for rubric-only
 "rubric":"<judge guidance text>",       // optional
 "workspace_s3_key":"tasks/t-1a2b3c4d/workspace.zip", // optional; zip unpacked into /workspace
 "limits":{"max_turns":40,"timeout_s":900,"max_tokens":200000},
 "created_at":"...","created_by":"seed|user"}
```
Tools enum: `files` (read_file, write_file, list_dir), `shell` (run_shell — cwd
/workspace, 60s per call timeout, output truncated to 8 KB), `python` (run_python — runs a
snippet in a subprocess). All tools are confined to `/workspace`.

### Match (`llm-arena-matches`)
```json
{"match_id":"m-...","gsi_pk":"MATCH","created_at":"...","task_id":"t-...","task_name":"...",
 "red":{"model_key":"ergo"},"blue":{"model_key":"opus-5-5"},
 "judge":{"model_key":"opus-5-5","mode":"single|both_orders"},
 "status":"queued|running|judging|complete|failed",
 "execution_arn":"...","error":null,
 "results":{"red":<ContestantResult>,"blue":<ContestantResult>},
 "verdict":<Verdict>, "elo_delta":{"red":+12.3,"blue":-12.3},"completed_at":"..."}
```

### ContestantResult — written by harness to `s3://<artifacts>/matches/<match_id>/<side>/result.json`
```json
{"match_id":"...","side":"red|blue","model_key":"ergo","bedrock_id":"...",
 "status":"finished|timeout|turn_limit|token_limit|error",
 "final_answer":"<model's final message>","error":null,
 "kpis":{"turns":17,"tool_calls":23,"tool_errors":2,"input_tokens":81234,"output_tokens":9120,
         "cost_usd":0.1087,"wall_clock_s":212.4,
         "check_passed":true,"check_output":"<truncated 4KB>","files_changed":3},
 "started_at":"...","finished_at":"..."}
```
Transcript: `matches/<match_id>/<side>/transcript.jsonl` (one JSON object per event:
`{"t":"...","type":"model|tool_call|tool_result|check","...":...}`).
Final workspace diff: `matches/<match_id>/<side>/workspace.diff`.

### Verdict (judge output, also at `matches/<match_id>/verdict.json`)
```json
{"winner":"red|blue|draw","judge_model_key":"opus-5-5","mode":"single|both_orders",
 "blinding":{"X":"red","Y":"blue"},          // the randomized mapping actually used
 "kpi_score":{"red":71.5,"blue":64.0},        // 0-100, deterministic (§7)
 "rubric_score":{"red":82,"blue":75},         // 0-100, from LLM judge
 "total":{"red":76.75,"blue":69.5},           // 0.5*kpi + 0.5*rubric
 "rationale":"<judge text, refers to X/Y, then de-blinded summary>",
 "raw_judgements":[...]}
```

### Rating (`llm-arena-ratings`)
`{"model_key":"ergo","elo":1500.0,"wins":0,"losses":0,"draws":0,"matches":0,"updated_at":"..."}`
Initial 1500, K=32, draw = 0.5.

## 6. Match workflow (Step Functions `llm-arena-match`, input `{"match_id": "..."}`)

1. `PrepareMatch` (Lambda `llm-arena-prepare-match`): load match+task, set status
   `running`, return `{match_id, task, red:{model_key,bedrock_id}, blue:{...}, subnets, sg}`.
2. `Contestants` — Parallel with two branches, each `ecs:runTask.sync` on cluster
   `llm-arena`, family `llm-arena-contestant`, FARGATE, public IP ENABLED, container
   overrides env: `MATCH_ID`, `SIDE`, `MODEL_KEY`, `BEDROCK_ID`, `TASK_ID`,
   `ARTIFACTS_BUCKET`, `TASKS_TABLE`. Each branch has a Catch → Pass that records
   `{"failed": true}` so one crash does not abort the match. Task size 1 vCPU / 2 GB.
3. `CollectKpis` (Lambda): read both result.json (synthesize `status:"error"` result
   if missing), store into match.results, set status `judging`.
4. `Judge` (Lambda `llm-arena-judge`): §7. Writes verdict to S3 and returns it.
5. `UpdateElo` (Lambda): update both ratings with a conditional write; compute deltas.
6. `Finalize` (Lambda): write verdict, elo_delta, status `complete`, completed_at.
Any uncaught state error → Catch → `Finalize` with `{"error": ...}` → status `failed`.

## 7. Judging

- **Blinding**: replace model names/keys with `Contestant X` / `Contestant Y`; scrub
  model display names and bedrock ids from final answers/diffs. Mapping randomized with
  `secrets.choice`.
- **Mode `single`**: one judge call. **Mode `both_orders`**: two calls with X/Y swapped
  (and presentation order swapped); rubric scores averaged; if the two calls disagree on
  winner and totals within 2 points, result is `draw`.
- **Judge input**: task prompt, rubric, each contestant's final answer, workspace diff
  (truncated 12 KB each), check result, KPI table. Judge must return strict JSON
  `{"X":{"score":0-100,"strengths":"...","weaknesses":"..."},"Y":{...},"winner":"X|Y|draw","rationale":"..."}`.
  Parse robustly (extract first JSON object); one retry on parse failure; else rubric
  scores 50/50 and rationale notes the failure.
- **KPI score (deterministic, 0-100)**: check_passed 40 pts (if task has a check; else
  redistribute proportionally); status finished 10; efficiency 50 split as turns 15,
  tool_calls 10, tool_errors 5, tokens 10, wall_clock 10 — each component scored
  relatively: the better contestant gets full points, the other gets
  `full * min(a,b)/max(a,b)` (lower is better; equal → both full). A non-finished
  contestant gets 0 efficiency points.
- `total = 0.5*kpi + 0.5*rubric`; winner = higher total; |diff| < 1.0 → draw.

## 8. HTTP API (API Gateway HTTP API `llm-arena-api`, single Lambda `llm-arena-api`, routes)

All routes under `/api`. JSON in/out. All routes except `POST /api/auth/redeem` and
`GET /api/health` require `Authorization: Bearer <session>` (Lambda authorizer
`llm-arena-authorizer`, simple response mode, cache 300s).

| Method | Path | Behavior |
|---|---|---|
| GET | /api/health | `{"ok":true}` |
| POST | /api/auth/redeem | body `{"token":"..."}` → `{"session":"...","expires_at":"..."}` (Lambda `llm-arena-auth-redeem`) |
| GET | /api/models | catalog §4 + rating fields |
| GET | /api/tasks | list tasks (no workspace contents) |
| GET | /api/tasks/{task_id} | one task |
| POST | /api/tasks | create user task: name, type, difficulty, prompt, tools, check_command?, rubric?, limits?; optional `workspace_files` `{path: content}` (≤ 200 KB total) zipped and stored to S3 |
| POST | /api/matches | body `{task_id, red, blue, judge_model_key?, judge_mode?}` (red≠blue, keys valid) → creates match (queued), starts execution, returns match |
| GET | /api/matches | latest 50 by created_at desc (GSI) |
| GET | /api/matches/{match_id} | match + live progress: if running, include `progress.{red,blue}` from `matches/<id>/<side>/progress.json` |
| GET | /api/matches/{match_id}/transcript/{side} | up to the last 500 transcript events |
| GET | /api/leaderboard | ratings sorted by elo desc, with win % |

Errors: `{"error":"<message>"}` with 400/401/404/500. CORS not needed (same origin via
CloudFront) but allow `*` for local dev.

Harness writes `progress.json` (`{"phase","started_at","turns","tool_calls","tokens","last_action","updated_at"}`,
`phase` = `starting` | `running` | `done`) at most every 3 s (plus at process start and at each model-call start) so
the UI can animate the live fight by polling every 2 s and show a "starting container" state before the first turn.

## 9. Magic-link auth

- No email. A magic link is minted by an operator with
  `python backend/auth/mint_magic_link.py --base-url <web_url> [--ttl-hours 72] [--max-uses 20]`
  (uses AWS creds): generates 32-byte urlsafe token, stores SHA-256 hash in
  `llm-arena-auth-tokens` with `expires_at_epoch`, `uses_left`, prints
  `<web_url>/#/magic?token=<token>`.
- The token lives in the URL FRAGMENT so link unfurlers never send it to the server.
  The SPA reads it, POSTs to `/api/auth/redeem`, stores the session in `localStorage`,
  and strips the fragment.
- Redeem: hash, conditional decrement `uses_left > 0` and not expired → issue session =
  `base64url(payload).base64url(HMAC-SHA256(secret,payload))`, payload
  `{"sub":"magic:<token_hash[:8]>","exp":<epoch +7d>}`. Secret from Secrets Manager
  `llm-arena/session-hmac` (random 64 bytes, created by infra/auth).
- Authorizer: verify signature (constant-time) + exp → `{"isAuthorized": true, "context":{"sub":...}}`.

## 10. Frontend

React 18 + Vite, `vite build --base=./`, no router library (hash-based tabs:
`#/arena`, `#/tasks`, `#/leaderboard`, `#/history`, `#/match/<id>`, `#/magic`). Visual
style = `frontend/mock-reference/` (BattleBots/mech, hazard stripes, red vs blue corners)
— reuse its CSS and Mech SVG. Real data from §8 API (`/api` relative). Unauthenticated →
"Access requires a magic link" screen. Arena: pick task (dropdown) + red/blue + judge +
mode → POST match → navigate to live match view polling every 2 s (progress bars from
progress.turns vs task.limits.max_turns, KPI tiles, transcript feed), then verdict banner
with KPI/rubric/total bars, blinding mapping, rationale, Elo delta. Tasks tab: list + add
form (with optional workspace files textarea, `path` header lines). Leaderboard + History
(click row → match view, transcript buttons). Dev: `VITE_API_BASE` env override.

## 11. Bolts and ownership (parallel unless noted)

| # | Bolt | Owns |
|---|---|---|
| B1 | infra-foundation | `infra/foundation/`, `scripts/bootstrap_state.sh` |
| B2 | harness | `harness/` |
| B3 | api | `backend/api/`, `backend/common/`, `infra/api/` |
| B4 | auth | `backend/auth/`, `infra/auth/` |
| B5 | orchestration + judge | `backend/orchestrator/`, `backend/judge/`, `infra/orchestration/` |
| B6 | frontend + web infra | `frontend/` (not mock-reference), `infra/web/` |
| B7 | task seed library | `tasks-seed/` |
| B8 | integration + deploy (AFTER B1–B7 merge) | `scripts/deploy.sh`, `scripts/smoke_test.py`, `README.md`, fixes anywhere |

Deploy order: bootstrap_state → foundation → auth → orchestration → api → web → push
harness image → seed tasks → upload frontend → invalidate CloudFront → smoke test → mint link.

Every bolt: unit tests with `pytest` (stub boto3 with `unittest.mock`/botocore Stubber —
no network, no moto), `terraform fmt -check` + `terraform validate` (with
`-backend=false`) when terraform is available, and a short `README.md` in its directory.
