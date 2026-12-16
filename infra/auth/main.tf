data "aws_caller_identity" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id

  # Deterministic names (SPEC §3). The tokens table is created by infra/foundation.
  tokens_table_name = "${var.prefix}-auth-tokens"
  tokens_table_arn  = "arn:aws:dynamodb:${var.region}:${local.account_id}:table/${local.tokens_table_name}"

  authorizer_name = "${var.prefix}-authorizer"
  redeem_name     = "${var.prefix}-auth-redeem"
}

# ---------------------------------------------------------------- HMAC secret

resource "random_password" "session_hmac" {
  length  = 64
  special = false
}

resource "aws_secretsmanager_secret" "session_hmac" {
  name                    = "${var.prefix}/session-hmac"
  description             = "HMAC-SHA256 key for LLM Arena session tokens"
  recovery_window_in_days = 0 # demo: allow immediate delete/recreate
}

resource "aws_secretsmanager_secret_version" "session_hmac" {
  secret_id     = aws_secretsmanager_secret.session_hmac.id
  secret_string = random_password.session_hmac.result
}

# ------------------------------------------------------------------- Packaging

# Both Lambdas ship the same source dir; the handler selects the entry point.
data "archive_file" "auth" {
  type        = "zip"
  source_dir  = "${path.module}/../../backend/auth"
  output_path = "${path.module}/build/auth.zip"
  excludes    = ["tests", "__pycache__", ".pytest_cache", "mint_magic_link.py", "README.md"]
}

# ----------------------------------------------------------------- Log groups

resource "aws_cloudwatch_log_group" "authorizer" {
  name              = "/aws/lambda/${local.authorizer_name}"
  retention_in_days = var.log_retention_days
}

resource "aws_cloudwatch_log_group" "redeem" {
  name              = "/aws/lambda/${local.redeem_name}"
  retention_in_days = var.log_retention_days
}

# ------------------------------------------------------------------ IAM roles

data "aws_iam_policy_document" "lambda_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

# --- authorizer: read the secret + write its own logs only
resource "aws_iam_role" "authorizer" {
  name               = "${local.authorizer_name}-role"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

data "aws_iam_policy_document" "authorizer" {
  statement {
    sid       = "ReadSessionSecret"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [aws_secretsmanager_secret.session_hmac.arn]
  }
  statement {
    sid       = "WriteLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.authorizer.arn}:*"]
  }
}

resource "aws_iam_role_policy" "authorizer" {
  name   = "inline"
  role   = aws_iam_role.authorizer.id
  policy = data.aws_iam_policy_document.authorizer.json
}

# --- redeem: read the secret + UpdateItem on the tokens table + logs
resource "aws_iam_role" "redeem" {
  name               = "${local.redeem_name}-role"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

data "aws_iam_policy_document" "redeem" {
  statement {
    sid       = "ReadSessionSecret"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [aws_secretsmanager_secret.session_hmac.arn]
  }
  statement {
    sid       = "RedeemToken"
    actions   = ["dynamodb:UpdateItem"]
    resources = [local.tokens_table_arn]
  }
  statement {
    sid       = "WriteLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.redeem.arn}:*"]
  }
}

resource "aws_iam_role_policy" "redeem" {
  name   = "inline"
  role   = aws_iam_role.redeem.id
  policy = data.aws_iam_policy_document.redeem.json
}

# ------------------------------------------------------------------- Lambdas

resource "aws_lambda_function" "authorizer" {
  function_name    = local.authorizer_name
  role             = aws_iam_role.authorizer.arn
  runtime          = "python3.12"
  handler          = "authorizer.handler"
  filename         = data.archive_file.auth.output_path
  source_code_hash = data.archive_file.auth.output_base64sha256
  # 128 MB cold-started in >5 s (boto3 import + Secrets Manager call) and timed out on the
  # first authorizer call in B8 smoke testing; 512 MB gives enough CPU for a ~1 s cold start.
  timeout          = 10
  memory_size      = 512

  environment {
    variables = {
      SESSION_SECRET_ID = aws_secretsmanager_secret.session_hmac.name
    }
  }

  depends_on = [aws_cloudwatch_log_group.authorizer, aws_iam_role_policy.authorizer]
}

resource "aws_lambda_function" "redeem" {
  function_name    = local.redeem_name
  role             = aws_iam_role.redeem.arn
  runtime          = "python3.12"
  handler          = "redeem.handler"
  filename         = data.archive_file.auth.output_path
  source_code_hash = data.archive_file.auth.output_base64sha256
  timeout          = 10
  memory_size      = 512

  environment {
    variables = {
      SESSION_SECRET_ID = aws_secretsmanager_secret.session_hmac.name
      AUTH_TOKENS_TABLE = local.tokens_table_name
    }
  }

  depends_on = [aws_cloudwatch_log_group.redeem, aws_iam_role_policy.redeem]
}
