# LLM Arena

Head-to-head competition platform for Amazon Bedrock models. Two models get the same task, the same
[Strands Agents](https://github.com/strands-agents/sdk-python) harness and the same tools, each in its own Fargate
container. Hard KPIs plus a blinded, position-randomized LLM judge pick the winner, and an Elo leaderboard tracks results.
The UI follows the approved BattleBots look in [`frontend/mock-reference/`](frontend/mock-reference/).

* Contract / design: [`specs/SPEC-llm-arena.md`](specs/SPEC-llm-arena.md)
* Per-component docs: `infra/*/README.md`, `backend/*/README.md`, `harness/README.md`, `tasks-seed/README.md`, `frontend/README.md`

## Architecture

```
Browser ──https──> CloudFront (d….cloudfront.net)
                     ├─ /*      -> S3 llm-arena-web-<acct>   (private, Origin Access Control; React SPA)
                     └─ /api/*  -> API Gateway HTTP API llm-arena-api
                                     ├─ Lambda authorizer llm-arena-authorizer (HMAC session, 300 s cache)
                                     ├─ POST /api/auth/redeem -> Lambda llm-arena-auth-redeem
                                     └─ Lambda llm-arena-api -> DynamoDB (tasks, matches, ratings), S3 artifacts,
                                                               states:StartExecution
Step Functions llm-arena-match
  PrepareMatch (λ) -> Parallel[ ecs:runTask.sync red | blue ]  (Fargate, 1 vCPU / 2 GB, X86_64, public IP, egress 443 only)
                   -> CollectKpis (λ) -> Judge (λ, Bedrock Converse) -> UpdateElo (λ, DynamoDB txn) -> Finalize (λ)
Contestant container (harness/, ECR llm-arena-harness:latest)
  Strands agent on a Bedrock inference profile; tools confined to /workspace; writes progress.json, transcript.jsonl,
  workspace.diff, result.json under s3://llm-arena-artifacts-<acct>/matches/<match_id>/<side>/
```

Terraform stacks (state in `s3://llm-arena-tfstate-<acct>`, one key per stack, native S3 lockfile):

| Stack | Creates |
|---|---|
| `infra/foundation` | VPC (2 public subnets, no NAT), contestant SG, 4 DynamoDB tables, artifacts + web buckets, ECR repo, ECS cluster, contestant IAM roles, log group, SSM params |
| `infra/imagebuild` | CodeBuild project `llm-arena-harness-build` + source bucket `llm-arena-imagebuild-<acct>`: builds `harness/` and pushes to ECR with **no local docker** (B8 addition) |
| `infra/auth` | Secrets Manager `llm-arena/session-hmac`, Lambdas `llm-arena-authorizer`, `llm-arena-auth-redeem` |
| `infra/orchestration` | ECS task definition `llm-arena-contestant`, 5 Lambdas, Step Functions `llm-arena-match` |
| `infra/api` | HTTP API `llm-arena-api`, Lambda `llm-arena-api`, authorizer + routes, SSM `/llm-arena/api_endpoint` |
| `infra/web` | CloudFront distribution (+ SPA-fallback function), site bucket policy, SSM `/llm-arena/web_url` |

## Deploy

Prerequisites: AWS credentials for the target account (admin-ish: IAM, Lambda, ECS, CloudFront, CodeBuild, ...), Python 3
with `boto3`, Node 20+/npm, `curl`, `unzip`. Terraform is pinned (`TF_VERSION`, default 1.10.5): a binary is reused only if you own it and it matches that version, otherwise it is downloaded to `~/.cache/llm-arena/tf-bin/<version>` and its SHA-256 is checked against HashiCorp's `SHA256SUMS` (fails closed; the GPG signature on the sums is verified too when `gpg` is installed, `TF_GPG_VERIFY=0` to skip). Docker is **not** needed.

```bash
scripts/deploy.sh
```

It runs, in order, and every step is idempotent (re-run it freely):

1. `scripts/bootstrap_state.sh` – state bucket `llm-arena-tfstate-<acct>`
2. `terraform apply` for foundation → imagebuild → auth → orchestration → api → web
3. `scripts/build_image.sh` – zips the git-tracked `harness/` files (same exclusion list as the `src-<hash>`, defined once in `scripts/harness_src.sh`; `.env*`, `*.pem`, `*.key`, tests and caches are excluded; polling is bounded by `BUILD_MAX_WAIT_S`, default 1800; `IMAGE_TAG` other than `latest` is rejected in CodeBuild mode), runs the CodeBuild project, prints `IMAGE_DIGEST=sha256:…`
   (skipped when `:latest` already carries the `src-<hash>` tag of the current harness source; `FORCE_IMAGE=1` to rebuild;
   `BUILD_MODE=docker` uses local docker instead)
4. `tasks-seed/load_seed.py` – 6 seed tasks into DynamoDB + workspace zips into S3
5. `npm ci && npm run build:prod` (runs `assert-not-mock.mjs`), upload to the site bucket (hashed assets
   `immutable`, `index.html` `no-cache`) in a no-404 order: new assets, then `index.html`, then the CloudFront invalidation, and only then deletion of stale assets. **The script refuses to deploy a mock build**
   (`VITE_MOCK` set, assert script failing, or `dist/.mock-build` present).
6. `scripts/smoke_test.py` against the CloudFront URL

Switches: `SKIP_INFRA`, `SKIP_IMAGE`, `FORCE_IMAGE`, `SKIP_SEED`, `SKIP_WEB`, `SKIP_SMOKE`, and `TF_PLAN_ONLY=1`
(runs `terraform plan -detailed-exitcode` per stack and exits with the worst code: 0 = no drift, 2 = changes pending, 1 = error beats 2).

Other tools: `python scripts/verify_models.py` (a real Bedrock Converse call per catalog model); `python scripts/verify_iam.py` (`iam:SimulatePrincipalPolicy` against the live contestant task role: GetObject allowed on `tasks/` and `matches/`, denied on `secrets/x`; ListBucket and tasks-table GetItem allowed). Guard tests: `scripts/test_deploy_guards.sh`, `scripts/test_bootstrap_state.sh` (stubbed aws/terraform, no AWS needed).

## Magic link (access)

```bash
python3 backend/auth/mint_magic_link.py --base-url https://<cloudfront-domain> [--ttl-hours 72] [--max-uses 20]
```

Prints `https://<domain>/#/magic?token=…`. The token is in the URL **fragment**, so unfurlers/servers never see it; the SPA
POSTs it to `/api/auth/redeem`, stores the 7-day bearer session in `localStorage` and strips the fragment. Only the SHA-256 of
the token is stored (table `llm-arena-auth-tokens`). Treat the link like a password; revoke by letting it expire, or rotate
the session key (see `backend/auth/README.md`) to log everyone out. Smoke tests mint their own 30-minute, 10-use link and never print it.

## Smoke test

`python3 scripts/smoke_test.py --base-url https://<cloudfront-domain>` checks: SPA root + extension-less SPA route served as HTML,
`/api/*` passthrough, 401 without a session, magic-link redeem, models/tasks/leaderboard, creating a task, a real match between two
Bedrock models (default `nova-2-lite` vs `haiku-5-5`, judge `haiku-5-5`) polled to completion, verdict + KPIs + transcripts +
Elo change, and redeem throttling (429). Exit code 0 only if all pass. A run costs a few cents.

## Costs and teardown

Idle cost is roughly nil (on-demand DynamoDB, Lambda, no NAT, no always-on compute; CloudFront and S3 are pay-per-use; Secrets Manager
is ~$0.40/month). Per match: two Fargate tasks (1 vCPU/2 GB, minutes) plus Bedrock tokens for contestants and judge — Opus-class
contestants/judge dominate (see the price table in the spec; the KPI cost column is an estimate).

Teardown (only the resources of this repo; reverse order):

```bash
for s in web api orchestration auth imagebuild foundation; do (cd infra/$s && terraform init -input=false -reconfigure \
  -backend-config="bucket=llm-arena-tfstate-$ACCT" -backend-config="key=$s/terraform.tfstate" \
  -backend-config=region=us-east-1 -backend-config=use_lockfile=true && terraform destroy -auto-approve); done
```

Empty the S3 buckets first (`llm-arena-web-*`, `llm-arena-artifacts-*`, `llm-arena-imagebuild-*`); the state bucket is created by
`bootstrap_state.sh` and is not managed by Terraform. The Secrets Manager secret is scheduled for deletion (7–30 day recovery window).

## B8 integration fixes (found while deploying)

| Area | Fix |
|---|---|
| `infra/auth` | Authorizer/redeem Lambdas: 128 MB / 5 s timed out on cold start (boto3 import + Secrets Manager) so the first authenticated request failed with 500. Now 512 MB, authorizer timeout 10 s. |
| `infra/foundation/iam.tf` | Contestant task role: removed the `s3:prefix` condition on `s3:ListBucket`. S3 does not populate `s3:prefix` for `GetObject`, so the conditioned grant never applied and a missing key returned 403 instead of 404. Verified on Fargate: a missing workspace key now yields `NoSuchKey`. |
| `infra/web` | CloudFront Function on the default behavior rewrites extension-less paths (e.g. `/arena`) to `/index.html`. (A distribution-wide `custom_error_response` would have turned `/api/*` 403/404 into HTML, so it is deliberately not used.) The app itself routes on the URL hash. |
| `infra/imagebuild` + `scripts/build_image.sh` | Docker-less image build via CodeBuild. `harness/Dockerfile` gained `ARG BASE_IMAGE` (CodeBuild uses the ECR Public mirror of `python:3.12-slim` to avoid Docker Hub pull limits). |
| `harness` | SIGTERM (ECS `StopTask`, 30 s grace) while a shell tool call was running waited for the call (up to 60 s) before writing `result.json`; the harness now kills running tool process groups on SIGTERM. Regression tests added (end-to-end SIGTERM during `run_shell`, plus races: SIGTERM during spawn, stale pgid). |

Step Functions timeout / StopTask (`ecs:runTask.sync`): verified empirically by setting `contestant_timeout_seconds=45` and
running a match whose agents `sleep 240`: the states timed out (`TaskTimedOut`), both ECS tasks were stopped by Step Functions
(`stopCode=UserInitiated`, reason "…Task state … was aborted"), no tasks were left running, and the match still finalized
(contestants recorded as `error`, judge/Elo ran). Note the state timeout is 1800 s while the API accepts `timeout_s` up to 3600;
runs requesting more than ~1700 s are cut off by the state machine. Because Step Functions does not wait for the stop to finish, `CollectKpis`
runs before the stopped harness has flushed its SIGTERM `result.json`, so such a side is recorded as `error` (the artifacts do land in S3 a few
seconds later). This only affects the backstop timeout; the harness's own `timeout_s` limit is enforced inside the container and produces a normal result.

## Accepted demo risks (collected from all stack READMEs)

* **Broad contestant task IAM role.** `llm-arena-contestant-task`: `bedrock:InvokeModel*/Converse*` on `*`, S3 get on `tasks/*`, get+put on
  `matches/*` of the artifacts bucket, `dynamodb:GetItem` on the tasks table. Code in the container shares that role; the agent's tool
  shell has a scrubbed environment and the harness is non-dumpable, but tools are not a kernel jail. Narrowing via per-run STS session
  policy / specific model ARNs is future work.
* **Self-reported KPIs.** KPIs and `check_passed` come from `result.json` written inside the contestant container and are not independently re-verified.
* **Contestants run in public subnets** with a public IP; egress is limited to TCP 443 by the security group (no NAT, no VPC endpoints), no ingress.
* **No WAF** at CloudFront; throttling is API Gateway only (stage 10 rps / burst 20; `/api/auth/redeem` 2 rps / burst 5). No per-user quotas on match/task creation.
* **Session in `localStorage`** (7-day stateless HMAC bearer, no per-session revocation; kill switch = rotate `llm-arena/session-hmac`).
  The CloudFront CSP (`default-src 'self'`) mitigates XSS but does not eliminate the risk. Authorizer cache is 300 s.
* **HMAC key in Terraform state** (`random_password`); the state bucket is private, encrypted, versioned, TLS-only.
* **Mutable ECR tag** `latest` (a re-push changes what runs without a Terraform change); ECR scan-on-push only.
* **`check_command` is user-authored shell** executed in the harness container; task creators are trusted magic-link holders.
* **The rubric and `check_command` are readable by a contestant process.** The contestant task role has `dynamodb:GetItem` on the
  tasks table and the harness loads the *full* task item (rubric and `check_command` included); only `prompt` and `tools` are put in the
  model's context. The agent's tool shell has a scrubbed environment (no AWS credentials) and the harness is non-dumpable, but
  code that got hold of the task-role credentials (tools are not a kernel jail) could read the whole item. Task creators and
  contestants are both demo-trusted, so this is an accepted demo risk. (Hiding the rubric from the contestant role would need a
  separate judge-only table/attribute or a loader that projects out those fields; future work.)
* **Image supply chain (`infra/imagebuild`).** The CodeBuild project runs with `privileged_mode = true` (Docker-in-Docker), and anyone with
  `s3:PutObject` on the imagebuild source bucket (`llm-arena-imagebuild-<acct>`) can influence the harness image that gets pushed to ECR
  and later runs with the contestant role. Mitigation: that bucket is deployer-only by IAM (no bucket policy grants anyone else write).
* **Base image by mutable tag.** The harness Dockerfile builds `FROM` the `python:3.12-slim` tag (ECR Public mirror in CodeBuild), not a
  digest, so a rebuild can pick up a different base. Future work: pin the digest.
* **`s3:ListBucket` on the whole artifacts bucket for the contestant role.** Needed so a missing key returns 404 `NoSuchKey` rather than 403
  (S3 does not send `s3:prefix` on `GetObject`, so the grant cannot be narrowed by prefix). Object reads stay limited to `tasks/*` and
  `matches/*`; `scripts/verify_iam.py` asserts this against the live role with `iam:SimulatePrincipalPolicy`. A contestant can therefore list all keys.
* **No automated test for the CloudFront SPA-fallback function** (`infra/web`); it is exercised only by the live smoke test assertions
  (`/arena` returns the app HTML; a missing `/assets/*.js` is not HTML 200; unknown `/api/*` paths are not rewritten).
* **Judge/Bedrock permissions** are scoped to `inference-profile/*` and `foundation-model/*`, not individual models; the bare key `ergo` is scrubbed as an English word in judge prompts.
* **Elo vs failed status:** a failure after the UpdateElo transaction commits can mark a match `failed` while ratings persist.
* **CORS `*`** on the API (header-based auth, no cookies); `GET /api/tasks` is an unpaginated scan.
* **Models:** all six catalog IDs answer Converse in this account. `us.amazon.ergo-1.0` returns a `reasoningContent` block before its text, so
  clients on an old boto3 (e.g. 1.35, as in the sandbox used for verification) see an empty reply; the harness image pins boto3 1.45.2 and Ergo works as a contestant.
* **Self-contained spec deviation:** Terraform >= 1.10 is required (S3 `use_lockfile`), not 1.6.

Built by code-crew (Yoda PM, Grogu implementers).
