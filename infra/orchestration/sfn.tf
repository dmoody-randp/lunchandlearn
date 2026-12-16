data "aws_iam_policy_document" "sfn_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["states.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
  }
}

resource "aws_iam_role" "sfn" {
  name               = "${var.prefix}-match-sfn-role"
  assume_role_policy = data.aws_iam_policy_document.sfn_assume.json
}

data "aws_iam_policy_document" "sfn" {
  statement {
    sid       = "RunContestantTasks"
    actions   = ["ecs:RunTask"]
    resources = ["arn:aws:ecs:${var.region}:${local.account_id}:task-definition/${local.task_family}:*"]
    condition {
      test     = "ArnEquals"
      variable = "ecs:cluster"
      values   = [data.aws_ecs_cluster.arena.arn]
    }
  }

  statement {
    sid       = "ManageContestantTasks"
    actions   = ["ecs:StopTask", "ecs:DescribeTasks"]
    resources = ["arn:aws:ecs:${var.region}:${local.account_id}:task/${local.cluster_name}/*"]
  }

  statement {
    sid       = "PassContestantRoles"
    actions   = ["iam:PassRole"]
    resources = [data.aws_iam_role.contestant_task.arn, data.aws_iam_role.contestant_exec.arn]
    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["ecs-tasks.amazonaws.com"]
    }
  }

  # Required for the .sync (run a job) integration pattern.
  statement {
    sid       = "SyncEvents"
    actions   = ["events:PutTargets", "events:PutRule", "events:DescribeRule"]
    resources = ["arn:aws:events:${var.region}:${local.account_id}:rule/StepFunctionsGetEventsForECSTaskRule"]
  }

  # MarkFailedDirect: last-resort failure marker used when the Finalize Lambda itself fails.
  statement {
    sid       = "MarkMatchFailedDirect"
    actions   = ["dynamodb:UpdateItem"]
    resources = [local.table_arn.matches]
  }

  statement {
    sid       = "InvokeMatchLambdas"
    actions   = ["lambda:InvokeFunction"]
    resources = [for f in aws_lambda_function.match : f.arn]
  }
}

resource "aws_iam_role_policy" "sfn" {
  name   = "match-workflow"
  role   = aws_iam_role.sfn.id
  policy = data.aws_iam_policy_document.sfn.json
}

resource "aws_sfn_state_machine" "match" {
  name     = "${var.prefix}-match"
  role_arn = aws_iam_role.sfn.arn
  type     = "STANDARD"

  definition = templatefile("${path.module}/asl/match.asl.json.tftpl", {
    prepare_match_arn          = aws_lambda_function.match["prepare_match"].arn
    collect_kpis_arn           = aws_lambda_function.match["collect_kpis"].arn
    judge_arn                  = aws_lambda_function.match["judge"].arn
    update_elo_arn             = aws_lambda_function.match["update_elo"].arn
    finalize_arn               = aws_lambda_function.match["finalize"].arn
    cluster_arn                = data.aws_ecs_cluster.arena.arn
    task_family                = aws_ecs_task_definition.contestant.family
    artifacts_bucket           = local.artifacts_bucket
    tasks_table                = local.tasks_table
    matches_table              = local.matches_table
    contestant_timeout_seconds = var.contestant_timeout_seconds
  })

  depends_on = [aws_iam_role_policy.sfn]
}
