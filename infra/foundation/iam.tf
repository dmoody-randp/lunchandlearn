data "aws_iam_policy_document" "ecs_tasks_assume" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
  }
}

# Task role: what the contestant container itself may do.
resource "aws_iam_role" "contestant_task" {
  name               = "${var.prefix}-contestant-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_assume.json
}

data "aws_iam_policy_document" "contestant_task" {
  statement {
    sid    = "BedrockInvoke"
    effect = "Allow"
    actions = [
      "bedrock:InvokeModel*",
      "bedrock:Converse*",
    ]
    resources = ["*"]
  }

  statement {
    sid       = "ArtifactsTasksRead"
    effect    = "Allow"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.artifacts.arn}/tasks/*"]
  }

  statement {
    sid       = "ArtifactsMatchesRW"
    effect    = "Allow"
    actions   = ["s3:GetObject", "s3:PutObject"]
    resources = ["${aws_s3_bucket.artifacts.arn}/matches/*"]
  }

  statement {
    sid       = "ArtifactsBucketList"
    effect    = "Allow"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.artifacts.arn]

    # No s3:prefix condition: S3 does not populate s3:prefix on GetObject, so a
    # conditioned ListBucket would never apply and a missing key would return
    # 403 AccessDenied instead of 404 NoSuchKey (B8 integration fix). Object
    # access stays limited to tasks/* and matches/* by the statements above.
  }

  statement {
    sid       = "TasksTableRead"
    effect    = "Allow"
    actions   = ["dynamodb:GetItem"]
    resources = [aws_dynamodb_table.tasks.arn]
  }
}

resource "aws_iam_role_policy" "contestant_task" {
  name   = "contestant-task"
  role   = aws_iam_role.contestant_task.id
  policy = data.aws_iam_policy_document.contestant_task.json
}

# Execution role: standard ECS exec (pull from ECR, write logs).
resource "aws_iam_role" "contestant_exec" {
  name               = "${var.prefix}-contestant-exec"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_assume.json
}

resource "aws_iam_role_policy_attachment" "contestant_exec" {
  role       = aws_iam_role.contestant_exec.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}
