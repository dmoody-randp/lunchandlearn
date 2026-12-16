# Source packaging. Each zip is built from its own directory only: backend/orchestrator ships its own
# copy of elo.py and models.py (identical to backend/judge's; a unit test enforces byte identity).
data "archive_file" "orchestrator" {
  type        = "zip"
  output_path = "${path.module}/build/orchestrator.zip"

  dynamic "source" {
    for_each = fileset("${local.backend_dir}/orchestrator", "*.py")
    content {
      content  = file("${local.backend_dir}/orchestrator/${source.value}")
      filename = source.value
    }
  }
}

data "archive_file" "judge" {
  type        = "zip"
  output_path = "${path.module}/build/judge.zip"

  dynamic "source" {
    for_each = fileset("${local.backend_dir}/judge", "*.py")
    content {
      content  = file("${local.backend_dir}/judge/${source.value}")
      filename = source.value
    }
  }
}

locals {
  lambdas = {
    prepare_match = {
      name    = "${var.prefix}-prepare-match"
      handler = "prepare_match.handler"
      zip     = data.archive_file.orchestrator
      timeout = 30
      memory  = 256
    }
    collect_kpis = {
      name    = "${var.prefix}-collect-kpis"
      handler = "collect_kpis.handler"
      zip     = data.archive_file.orchestrator
      timeout = 60
      memory  = 256
    }
    judge = {
      name    = "${var.prefix}-judge"
      handler = "judge.handler"
      zip     = data.archive_file.judge
      timeout = 600
      memory  = 512
    }
    update_elo = {
      name    = "${var.prefix}-update-elo"
      handler = "update_elo.handler"
      zip     = data.archive_file.orchestrator
      timeout = 60
      memory  = 256
    }
    finalize = {
      name    = "${var.prefix}-finalize"
      handler = "finalize.handler"
      zip     = data.archive_file.orchestrator
      timeout = 30
      memory  = 256
    }
  }

  lambda_env = {
    ARTIFACTS_BUCKET = local.artifacts_bucket
    TASKS_TABLE      = local.tasks_table
    MATCHES_TABLE    = local.matches_table
    RATINGS_TABLE    = local.ratings_table
  }

  table_arn = {
    tasks   = "arn:aws:dynamodb:${var.region}:${local.account_id}:table/${local.tasks_table}"
    matches = "arn:aws:dynamodb:${var.region}:${local.account_id}:table/${local.matches_table}"
    ratings = "arn:aws:dynamodb:${var.region}:${local.account_id}:table/${local.ratings_table}"
  }
}

resource "aws_cloudwatch_log_group" "lambda" {
  for_each          = local.lambdas
  name              = "/aws/lambda/${each.value.name}"
  retention_in_days = var.log_retention_days
}

data "aws_iam_policy_document" "lambda_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "lambda" {
  for_each           = local.lambdas
  name               = "${each.value.name}-role"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

# Every Lambda may only write to its own log group.
data "aws_iam_policy_document" "lambda_logs" {
  for_each = local.lambdas
  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.lambda[each.key].arn}:*"]
  }
}

resource "aws_iam_role_policy" "lambda_logs" {
  for_each = local.lambdas
  name     = "logs"
  role     = aws_iam_role.lambda[each.key].id
  policy   = data.aws_iam_policy_document.lambda_logs[each.key].json
}

# --- prepare_match: read match + task, mark match running, read network SSM params.
data "aws_iam_policy_document" "prepare_match" {
  statement {
    actions   = ["dynamodb:GetItem"]
    resources = [local.table_arn.matches, local.table_arn.tasks]
  }
  statement {
    actions   = ["dynamodb:UpdateItem"]
    resources = [local.table_arn.matches]
  }
  statement {
    actions = ["ssm:GetParameter"]
    resources = [
      "arn:aws:ssm:${var.region}:${local.account_id}:parameter/${var.prefix}/subnet_ids",
      "arn:aws:ssm:${var.region}:${local.account_id}:parameter/${var.prefix}/contestant_sg_id",
    ]
  }
}

# --- collect_kpis: read result.json, store results on the match.
data "aws_iam_policy_document" "collect_kpis" {
  # Without s3:ListBucket a missing key returns 403 AccessDenied instead of 404 NoSuchKey, which the
  # code now (deliberately) treats as a hard error. The s3:prefix condition key is not sent on GetObject,
  # so this grant cannot be narrowed by prefix.
  statement {
    actions   = ["s3:ListBucket"]
    resources = ["arn:aws:s3:::${local.artifacts_bucket}"]
  }
  statement {
    actions   = ["s3:GetObject"]
    resources = ["arn:aws:s3:::${local.artifacts_bucket}/matches/*"]
  }
  statement {
    actions   = ["dynamodb:UpdateItem"]
    resources = [local.table_arn.matches]
  }
}

# --- judge: read diffs, write verdict.json, invoke the judge model (the Bedrock Converse API is
# authorized by bedrock:InvokeModel; there is no separate Converse IAM action).
data "aws_iam_policy_document" "judge" {
  # Without s3:ListBucket a missing key returns 403 AccessDenied instead of 404 NoSuchKey, which the
  # code now (deliberately) treats as a hard error. The s3:prefix condition key is not sent on GetObject,
  # so this grant cannot be narrowed by prefix.
  statement {
    actions   = ["s3:ListBucket"]
    resources = ["arn:aws:s3:::${local.artifacts_bucket}"]
  }
  statement {
    actions   = ["s3:GetObject"]
    resources = ["arn:aws:s3:::${local.artifacts_bucket}/matches/*"]
  }
  statement {
    actions   = ["s3:PutObject"]
    resources = ["arn:aws:s3:::${local.artifacts_bucket}/matches/*/verdict.json"]
  }
  statement {
    actions = ["bedrock:InvokeModel"]
    resources = [
      "arn:aws:bedrock:*:${local.account_id}:inference-profile/*",
      "arn:aws:bedrock:*::foundation-model/*",
    ]
  }
}

# --- update_elo: transactional rating + elo_delta write.
data "aws_iam_policy_document" "update_elo" {
  statement {
    actions   = ["dynamodb:GetItem"]
    resources = [local.table_arn.ratings, local.table_arn.matches]
  }
  statement {
    actions   = ["dynamodb:PutItem", "dynamodb:UpdateItem"]
    resources = [local.table_arn.ratings, local.table_arn.matches]
  }
}

# --- finalize: write terminal match state.
data "aws_iam_policy_document" "finalize" {
  statement {
    actions   = ["dynamodb:UpdateItem"]
    resources = [local.table_arn.matches]
  }
}

locals {
  lambda_policy_json = {
    prepare_match = data.aws_iam_policy_document.prepare_match.json
    collect_kpis  = data.aws_iam_policy_document.collect_kpis.json
    judge         = data.aws_iam_policy_document.judge.json
    update_elo    = data.aws_iam_policy_document.update_elo.json
    finalize      = data.aws_iam_policy_document.finalize.json
  }
}

resource "aws_iam_role_policy" "lambda_access" {
  for_each = local.lambdas
  name     = "access"
  role     = aws_iam_role.lambda[each.key].id
  policy   = local.lambda_policy_json[each.key]
}

resource "aws_lambda_function" "match" {
  for_each = local.lambdas

  function_name    = each.value.name
  role             = aws_iam_role.lambda[each.key].arn
  runtime          = "python3.12"
  handler          = each.value.handler
  filename         = each.value.zip.output_path
  source_code_hash = each.value.zip.output_base64sha256
  timeout          = each.value.timeout
  memory_size      = each.value.memory

  environment {
    variables = local.lambda_env
  }

  depends_on = [
    aws_cloudwatch_log_group.lambda,
    aws_iam_role_policy.lambda_logs,
    aws_iam_role_policy.lambda_access,
  ]
}
