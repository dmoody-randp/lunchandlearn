# infra/orchestration — Step Functions + match Lambdas + contestant task definition (bolt B5)

Terraform (`>= 1.6`, `hashicorp/aws ~> 5.0`, `hashicorp/archive ~> 2.4`), empty `backend "s3" {}`
(configure with `-backend-config`; key `orchestration/terraform.tfstate`).

Creates:
- ECS task definition family `llm-arena-contestant` (container `contestant`, image
  `<acct>.dkr.ecr.us-east-1.amazonaws.com/llm-arena-harness:latest`, 1 vCPU / 2 GB Fargate, awslogs →
  `/llm-arena/contestant`), using B1's roles `llm-arena-contestant-task` / `llm-arena-contestant-exec` by name.
- Five Lambdas (`llm-arena-prepare-match|collect-kpis|judge|update-elo|finalize`), each with its own
  least-privilege role and log group.
- Step Functions `llm-arena-match` (`asl/match.asl.json.tftpl`) and its role (`ecs:RunTask` on the family,
  `iam:PassRole` on the two contestant roles, EventBridge managed rule for `.sync`, `lambda:InvokeFunction`,
  and `dynamodb:UpdateItem` on the matches table only, for the `MarkFailedDirect` state).

If the `Finalize` Lambda itself fails (after its Retry), a Catch routes to `MarkFailedDirect`, which marks the
match `failed` directly through the Step Functions DynamoDB SDK integration, then ends.

The Judge Lambda calls Bedrock with `bedrock:InvokeModel` (the Converse API needs no separate action) and
the judge and collect-kpis Lambdas also hold `s3:ListBucket` on the artifacts bucket so a missing object returns
404 `NoSuchKey` rather than 403 (the code treats only `NoSuchKey` as "not written").

Requires (from `infra/foundation`, looked up by name): ECS cluster `llm-arena`, the two IAM roles, tables,
artifacts bucket, SSM params. Output `state_machine_arn` is for the API stack (`states:StartExecution`).

```
terraform init -backend=false && terraform validate
terraform init -backend-config="bucket=llm-arena-tfstate-<acct>" -backend-config="key=orchestration/terraform.tfstate" \
  -backend-config="region=us-east-1" -backend-config="use_lockfile=true"
```

## Security notes / accepted demo risks

- **(a) Self-reported KPIs.** KPIs and `check_passed` come from `result.json`, which is written by the harness
  inside the contestant container, and are not independently re-verified. Accepted for the demo. The Lambdas
  only bound the data (256 KB cap, field/type whitelist, truncation); they do not prove it true.
- **(b) Mutable image tag.** The contestant image is referenced by the mutable tag `latest`
  (`var.image_tag`), so a re-push changes what runs without a Terraform change.
- **(c) Public subnets.** Contestant tasks run in public subnets with `AssignPublicIp = ENABLED`.
- **(d) Broad Bedrock IAM.** The judge's Bedrock permissions are scoped to `inference-profile/*` and
  `foundation-model/*`, not to specific models.
- **(e) `ergo` scrubbing.** The bare catalog key `ergo` is scrubbed as an ordinary English word in judge
  prompts (blinding trade-off accepted: it may redact the word in contestant text).
- **(f) Unverified: task stop on timeout.** It is not verified whether `ecs:runTask.sync` stops the ECS task
  when the state's `TimeoutSeconds` fires. To be checked in the B8 smoke test.
- **(g) Elo vs. failed status.** An `UpdateElo` failure after its DynamoDB transaction commits (for example a
  lost response) can mark the match `failed` while the rating changes persist. A retry is idempotent (the
  stored `elo_delta` is returned) but a terminal failure is not rolled back.
