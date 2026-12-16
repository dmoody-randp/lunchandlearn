# backend/orchestrator — match workflow Lambdas (bolt B5)

Python 3.12, stdlib + boto3. All four are packaged into one zip by `infra/orchestration` from this directory
only. The zip ships its own copy of `elo.py` and `models.py`, which must be byte-identical to
`backend/judge/elo.py` / `models.py` (a test enforces this); Terraform does not copy them from `backend/judge/`.

| Lambda | Module | Does |
|---|---|---|
| `llm-arena-prepare-match` | `prepare_match.py` | Loads match + task, validates red/blue/judge model keys and judge `mode` (before anything is marked running), sets `status=running` (+ `execution_arn`), resolves Bedrock ids, reads Fargate subnets / SG from SSM `/llm-arena/subnet_ids` and `/llm-arena/contestant_sg_id`. |
| `llm-arena-collect-kpis` | `collect_kpis.py` | Reads both `result.json` (256 KB cap checked via `ContentLength`; fields/types whitelisted, `error`/`status` truncated to 2000 chars, null `kpis` coerced to `{}`). A missing (`NoSuchKey`), oversized, corrupt or wrong-shape one is replaced by a synthesized `status:"error"` result (all-zero KPIs); every other S3 error is re-raised for the state machine's Retry/Catch. Stores `results`, sets `status=judging`. |
| `llm-arena-update-elo` | `update_elo.py` | One DynamoDB transaction: both ratings (conditional on the `matches` counter / `attribute_not_exists`) plus `elo_delta` on the match (conditional on `attribute_not_exists(elo_delta)`), so retries are idempotent. Retries on conflicts (8 attempts, jittered). |
| `llm-arena-finalize` | `finalize.py` | `complete` (verdict, elo_delta, completed_at) or `failed` (error string) — failure input is the workflow state plus the Catch `error`. |

The judge Lambda lives in `backend/judge/`.

Data flow in the state machine (`infra/orchestration/asl/match.asl.json.tftpl`):
`$.prepare` → `$.contestants` → `$.collected.results` → `$.judged.verdict` → UpdateElo output
`{match_id, verdict, elo_delta}` → Finalize.

Tests: `python3 -m pytest backend/orchestrator -q`.
