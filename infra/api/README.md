# infra/api

Terraform stack for the API tier (SPEC §8/§9):

- HTTP API `llm-arena-api` (`$default` stage, auto-deploy) and Lambda `llm-arena-api`
  (code from `backend/api` + `backend/common`, packaged with `archive_file`).
- IAM role `llm-arena-api-lambda`: least privilege on the named DynamoDB tables
  (`llm-arena-tasks`, `-matches` + `by_created` index, `-ratings`), artifacts bucket
  (`GetObject` on `matches/*`, `PutObject` on `tasks/*`, `ListBucket` so missing keys
  return 404) and `states:StartExecution` on `llm-arena-match`.
- Lambda REQUEST authorizer (payload 2.0, simple responses, 300 s cache, identity source
  `Authorization`) pointing at the existing `llm-arena-authorizer` function (infra/auth)
  plus the `lambda:InvokeFunction` permission for it.
- Routes: all §8 routes except health/redeem use the authorizer; `GET /api/health` is
  open; `POST /api/auth/redeem` is open and integrates `llm-arena-auth-redeem`
  (infra/auth) with its own invoke permission.
- SSM parameter `/llm-arena/api_endpoint` (HTTP API base URL).

Cross-stack references are data sources by deterministic name:
`aws_lambda_function` `llm-arena-authorizer` / `llm-arena-auth-redeem` and
`aws_sfn_state_machine` `llm-arena-match`. Deploy `auth` and `orchestration` first.

```
terraform init -backend=false && terraform validate     # offline checks
terraform init -backend-config=... && terraform apply   # via scripts/deploy.sh
```
