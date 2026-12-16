data "aws_caller_identity" "current" {}

locals {
  account_id       = data.aws_caller_identity.current.account_id
  artifacts_bucket = "${var.prefix}-artifacts-${local.account_id}"
  tasks_table      = "${var.prefix}-tasks"
  matches_table    = "${var.prefix}-matches"
  ratings_table    = "${var.prefix}-ratings"
  cluster_name     = var.prefix
  task_family      = "${var.prefix}-contestant"
  contestant_log   = "/${var.prefix}/contestant"

  backend_dir = "${path.module}/../../backend"
}

# Created by infra/foundation (B1): cluster and the two contestant roles, referenced by name.
data "aws_ecs_cluster" "arena" {
  cluster_name = local.cluster_name
}

data "aws_iam_role" "contestant_task" {
  name = "${var.prefix}-contestant-task"
}

data "aws_iam_role" "contestant_exec" {
  name = "${var.prefix}-contestant-exec"
}

resource "aws_ecs_task_definition" "contestant" {
  family                   = local.task_family
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.contestant_cpu
  memory                   = var.contestant_memory
  task_role_arn            = data.aws_iam_role.contestant_task.arn
  execution_role_arn       = data.aws_iam_role.contestant_exec.arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }

  container_definitions = jsonencode([
    {
      name      = "contestant"
      image     = "${local.account_id}.dkr.ecr.${var.region}.amazonaws.com/${var.prefix}-harness:${var.image_tag}"
      essential = true
      environment = [
        { name = "AWS_REGION", value = var.region },
        { name = "ARTIFACTS_BUCKET", value = local.artifacts_bucket },
        { name = "TASKS_TABLE", value = local.tasks_table },
      ]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = local.contestant_log
          "awslogs-region"        = var.region
          "awslogs-stream-prefix" = "contestant"
        }
      }
    }
  ])

  tags = {
    project = "llm-arena"
  }
}
