# infra/auth

Terraform for bolt B4: Secrets Manager secret `llm-arena/session-hmac`
(`random_password(64)`), Lambdas `llm-arena-authorizer` and `llm-arena-auth-redeem`
(same zip from `backend/auth/`, different handlers), and least-privilege roles:

- authorizer: `secretsmanager:GetSecretValue` on the secret + its log group.
- redeem: the same, plus `dynamodb:UpdateItem` on `llm-arena-auth-tokens` (table created by `infra/foundation`).

The stack does not create API Gateway wiring; `infra/api` references the Lambdas by name
(outputs `authorizer_invoke_arn` / `redeem_invoke_arn` are also exported) and adds the
`aws_lambda_permission` for API Gateway.

```bash
terraform init -backend-config=... # backend "s3" {} is empty; see scripts/deploy.sh
terraform apply
```

Offline check: `terraform fmt -check && terraform init -backend=false && terraform validate`.
