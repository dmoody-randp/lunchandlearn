# infra/foundation

Terraform stack (bolt B1) holding the shared, long-lived LLM Arena resources. Names are
deterministic per `specs/SPEC-llm-arena.md` §3; other stacks reference them by name or via SSM.

## Resources

| Area | Resources |
|---|---|
| Network | VPC (`10.42.0.0/16`), 2 public subnets in 2 AZs, IGW, public route table (no NAT), contestant SG (egress TCP 443 only, no ingress) |
| DynamoDB (on-demand, PITR off) | `llm-arena-tasks`, `llm-arena-matches` (+GSI `by_created`: `gsi_pk`/`created_at`), `llm-arena-ratings`, `llm-arena-auth-tokens` (TTL `expires_at_epoch`) |
| S3 (block public access, SSE-S3) | `llm-arena-artifacts-<account_id>` (objects expire after 30 d; TLS-only bucket policy), `llm-arena-web-<account_id>` |
| ECR | `llm-arena-harness` (scan on push, keep last 10 images) |
| ECS | cluster `llm-arena` (container insights disabled) |
| IAM | `llm-arena-contestant-task` (Bedrock `InvokeModel*`/`Converse*` on `*`; S3 get on `artifacts/tasks/*`, get+put on `artifacts/matches/*`, list limited to those prefixes; DynamoDB `GetItem` only on tasks), `llm-arena-contestant-exec` (`AmazonECSTaskExecutionRolePolicy`) |
| Logs | `/llm-arena/contestant` (14 d retention) |
| SSM | `/llm-arena/vpc_id`, `/llm-arena/subnet_ids` (StringList), `/llm-arena/contestant_sg_id` |

All resources are tagged `project = llm-arena` (provider `default_tags`).

## Variables

| Name | Default | Notes |
|---|---|---|
| `prefix` | `llm-arena` | name prefix; the spec's names assume the default |
| `region` | `us-east-1` | |
| `vpc_cidr` | `10.42.0.0/16` | |
| `log_retention_days` | `14` | |
| `artifacts_expiration_days` | `30` | |

## Outputs

`account_id`, `vpc_id`, `subnet_ids`, `contestant_sg_id`, `{tasks,matches,ratings,auth_tokens}_table_{name,arn}`,
`artifacts_bucket[_arn]`, `web_bucket[_arn]`, `ecr_repository_{url,arn}`, `ecs_cluster_{name,arn}`,
`contestant_{task,exec}_role_arn`, `contestant_log_group`.

## Requirements

Terraform **>= 1.10** (`required_version = ">= 1.10"`). The S3 backend uses the native lockfile
(`use_lockfile = true`), which needs 1.10. This deliberately deviates from SPEC's `>= 1.6`.

## Usage

The backend is declared empty (`backend "s3" {}`); config is supplied at init time:

```bash
scripts/bootstrap_state.sh          # once: creates llm-arena-tfstate-<account_id>
ACCT=$(aws sts get-caller-identity --query Account --output text)
cd infra/foundation
terraform init \
  -backend-config="bucket=llm-arena-tfstate-${ACCT}" \
  -backend-config="key=foundation/terraform.tfstate" \
  -backend-config="region=us-east-1" \
  -backend-config="use_lockfile=true"
terraform apply
```

Validate without a backend: `terraform fmt -check -recursive && terraform init -backend=false && terraform validate`.

## Notes

- The ECR repo uses `force_delete = true` so `terraform destroy` works with images present.
  S3 buckets do not use `force_destroy`; empty them before destroy.
- The ECS task definition (`llm-arena-contestant`) is owned by `infra/orchestration`; it should use the
  two role names above and log group `/llm-arena/contestant`.

## Security notes / accepted demo risks

- **(a) Public subnets, HTTPS-only egress.** Contestant tasks run in public subnets with egress limited to
  TCP 443 to `0.0.0.0/0` by design (no NAT gateway / VPC endpoints for the demo). No ingress is allowed.
- **(b) Bedrock on `*`.** `bedrock:InvokeModel*`/`Converse*` are allowed on `Resource: "*"` (demo). For
  production, tighten to specific model / inference-profile ARNs and add an AWS Budget.
- **(c) DNS is not filtered by security groups.** Traffic to the Amazon-provided VPC resolver is not subject
  to security-group rules, so 443-only egress does not break name resolution (no UDP 53 rule is needed or added).
- **(d) Mutable ECR tags.** The ECR repository keeps mutable tags because the pipeline deploys `:latest`.
- **(e) Post-apply egress check.** Confirm egress is only tcp/443:

  ```bash
  aws ec2 describe-security-groups --filters Name=group-name,Values=llm-arena-contestant \
    --query 'SecurityGroups[].IpPermissionsEgress'
  ```

  (`llm-arena-contestant` is `${var.prefix}-contestant`.)
- **TLS-only buckets.** The artifacts bucket has a bucket policy denying `aws:SecureTransport = false`
  (`s3.tf`), and `scripts/bootstrap_state.sh` applies the same deny to the state bucket. The **web bucket
  intentionally has no bucket policy in this stack**: `infra/web` owns its CloudFront OAC policy, and two
  `aws_s3_bucket_policy` resources on one bucket would conflict.
- **Tests.** `scripts/test_bootstrap_state.sh` exercises the bootstrap script's exists / 404 / 403 handling
  against a stubbed `aws`.
