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
  `iam:PassRole` on the two contestant roles, EventBridge managed rule for `.sync`, `lambda:InvokeFunction`).

Requires (from `infra/foundation`, looked up by name): ECS cluster `llm-arena`, the two IAM roles, tables,
artifacts bucket, SSM params. Output `state_machine_arn` is for the API stack (`states:StartExecution`).

```
terraform init -backend=false && terraform validate
terraform init -backend-config="bucket=llm-arena-tfstate-<acct>" -backend-config="key=orchestration/terraform.tfstate" \
  -backend-config="region=us-east-1" -backend-config="use_lockfile=true"
```
