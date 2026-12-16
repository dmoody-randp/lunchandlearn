data "aws_caller_identity" "current" {}

data "aws_partition" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id
  partition  = data.aws_partition.current.partition

  tasks_table_name   = "${var.prefix}-tasks"
  matches_table_name = "${var.prefix}-matches"
  ratings_table_name = "${var.prefix}-ratings"
  artifacts_bucket   = "${var.prefix}-artifacts-${local.account_id}"

  table_arn_prefix = "arn:${local.partition}:dynamodb:${var.region}:${local.account_id}:table"

  tags = {
    project = "llm-arena"
  }
}

# --- Resources owned by other stacks, referenced by deterministic name --------

# Step Functions state machine "llm-arena-match" (infra/orchestration).
data "aws_sfn_state_machine" "match" {
  name = "${var.prefix}-match"
}

# Lambda authorizer + redeem Lambdas (infra/auth).
data "aws_lambda_function" "authorizer" {
  function_name = "${var.prefix}-authorizer"
}

data "aws_lambda_function" "auth_redeem" {
  function_name = "${var.prefix}-auth-redeem"
}

# --- API Lambda -----------------------------------------------------------------

# Package backend/api/*.py at the zip root and backend/common/*.py under common/.
data "archive_file" "api" {
  type        = "zip"
  output_path = "${path.module}/build/llm-arena-api.zip"

  dynamic "source" {
    for_each = fileset("${path.module}/../../backend/api", "*.py")
    content {
      filename = source.value
      content  = file("${path.module}/../../backend/api/${source.value}")
    }
  }

  dynamic "source" {
    for_each = fileset("${path.module}/../../backend/common", "*.py")
    content {
      filename = "common/${source.value}"
      content  = file("${path.module}/../../backend/common/${source.value}")
    }
  }
}

resource "aws_cloudwatch_log_group" "api" {
  name              = "/aws/lambda/${var.prefix}-api"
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

resource "aws_iam_role" "api" {
  name               = "${var.prefix}-api-lambda"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

data "aws_iam_policy_document" "api" {
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.api.arn}:*"]
  }

  statement {
    sid       = "TasksTable"
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:Scan"]
    resources = ["${local.table_arn_prefix}/${local.tasks_table_name}"]
  }

  statement {
    sid     = "MatchesTable"
    actions = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:Query"]
    resources = [
      "${local.table_arn_prefix}/${local.matches_table_name}",
      "${local.table_arn_prefix}/${local.matches_table_name}/index/by_created",
    ]
  }

  statement {
    sid       = "RatingsTable"
    actions   = ["dynamodb:GetItem", "dynamodb:Scan"]
    resources = ["${local.table_arn_prefix}/${local.ratings_table_name}"]
  }

  statement {
    sid       = "ReadMatchArtifacts"
    actions   = ["s3:GetObject"]
    resources = ["arn:${local.partition}:s3:::${local.artifacts_bucket}/matches/*"]
  }

  statement {
    sid       = "WriteTaskWorkspaces"
    actions   = ["s3:PutObject"]
    resources = ["arn:${local.partition}:s3:::${local.artifacts_bucket}/tasks/*"]
  }

  # Without ListBucket, S3 answers 403 instead of 404 for missing keys, which
  # the handler relies on (progress.json / transcript.jsonl may not exist yet).
  # NOTE: deliberately NO s3:prefix condition: S3 does not populate s3:prefix when it
  # authorizes ListBucket for a GetObject on a missing key, so a prefix condition would turn
  # the expected 404 back into a 403.
  statement {
    sid       = "ListArtifactsForNotFound"
    actions   = ["s3:ListBucket"]
    resources = ["arn:${local.partition}:s3:::${local.artifacts_bucket}"]
  }

  statement {
    sid       = "StartMatchExecution"
    actions   = ["states:StartExecution"]
    resources = [data.aws_sfn_state_machine.match.arn]
  }
}

resource "aws_iam_role_policy" "api" {
  name   = "${var.prefix}-api-lambda"
  role   = aws_iam_role.api.id
  policy = data.aws_iam_policy_document.api.json
}

resource "aws_lambda_function" "api" {
  function_name    = "${var.prefix}-api"
  role             = aws_iam_role.api.arn
  runtime          = "python3.12"
  handler          = "handler.lambda_handler"
  filename         = data.archive_file.api.output_path
  source_code_hash = data.archive_file.api.output_base64sha256
  memory_size      = var.lambda_memory_mb
  timeout          = var.lambda_timeout_s

  environment {
    variables = {
      PREFIX            = var.prefix
      TASKS_TABLE       = local.tasks_table_name
      MATCHES_TABLE     = local.matches_table_name
      RATINGS_TABLE     = local.ratings_table_name
      ARTIFACTS_BUCKET  = local.artifacts_bucket
      STATE_MACHINE_ARN = data.aws_sfn_state_machine.match.arn
    }
  }

  depends_on = [aws_cloudwatch_log_group.api, aws_iam_role_policy.api]
}

# --- HTTP API ---------------------------------------------------------------------

resource "aws_apigatewayv2_api" "api" {
  name          = "${var.prefix}-api"
  protocol_type = "HTTP"
}

resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.api.id
  name        = "$default"
  auto_deploy = true

  # Stage-wide throttle (requests/second steady rate, burst capacity). This is the only
  # abuse limit on the API; there are no per-user quotas (see README "Security notes").
  default_route_settings {
    throttling_burst_limit = 20
    throttling_rate_limit  = 10
  }

  # Stricter limit for the unauthenticated magic-link redemption route.
  route_settings {
    route_key              = aws_apigatewayv2_route.auth_redeem.route_key
    throttling_burst_limit = 5
    throttling_rate_limit  = 2
  }
}

resource "aws_apigatewayv2_integration" "api" {
  api_id                 = aws_apigatewayv2_api.api.id
  integration_type       = "AWS_PROXY"
  integration_method     = "POST"
  integration_uri        = aws_lambda_function.api.invoke_arn
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_integration" "auth_redeem" {
  api_id                 = aws_apigatewayv2_api.api.id
  integration_type       = "AWS_PROXY"
  integration_method     = "POST"
  integration_uri        = data.aws_lambda_function.auth_redeem.invoke_arn
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_authorizer" "session" {
  api_id                            = aws_apigatewayv2_api.api.id
  name                              = "${var.prefix}-authorizer"
  authorizer_type                   = "REQUEST"
  authorizer_uri                    = data.aws_lambda_function.authorizer.invoke_arn
  authorizer_payload_format_version = "2.0"
  enable_simple_responses           = true
  authorizer_result_ttl_in_seconds  = 300
  identity_sources                  = ["$request.header.Authorization"]
}

locals {
  # Routes served by the API Lambda and protected by the authorizer (SPEC section 8).
  protected_routes = [
    "GET /api/models",
    "GET /api/tasks",
    "GET /api/tasks/{task_id}",
    "POST /api/tasks",
    "POST /api/matches",
    "GET /api/matches",
    "GET /api/matches/{match_id}",
    "GET /api/matches/{match_id}/transcript/{side}",
    "GET /api/leaderboard",
  ]
}

resource "aws_apigatewayv2_route" "protected" {
  for_each = toset(local.protected_routes)

  api_id             = aws_apigatewayv2_api.api.id
  route_key          = each.value
  target             = "integrations/${aws_apigatewayv2_integration.api.id}"
  authorization_type = "CUSTOM"
  authorizer_id      = aws_apigatewayv2_authorizer.session.id
}

# Unauthenticated: health check (served by the API Lambda).
resource "aws_apigatewayv2_route" "health" {
  api_id             = aws_apigatewayv2_api.api.id
  route_key          = "GET /api/health"
  target             = "integrations/${aws_apigatewayv2_integration.api.id}"
  authorization_type = "NONE"
}

# Unauthenticated: magic-link redemption (served by llm-arena-auth-redeem).
resource "aws_apigatewayv2_route" "auth_redeem" {
  api_id             = aws_apigatewayv2_api.api.id
  route_key          = "POST /api/auth/redeem"
  target             = "integrations/${aws_apigatewayv2_integration.auth_redeem.id}"
  authorization_type = "NONE"
}

# --- Invoke permissions -----------------------------------------------------------

resource "aws_lambda_permission" "api" {
  statement_id  = "AllowHttpApiInvoke-${aws_apigatewayv2_api.api.id}"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.api.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.api.execution_arn}/*/*"
}

resource "aws_lambda_permission" "auth_redeem" {
  statement_id  = "AllowHttpApiInvoke-${aws_apigatewayv2_api.api.id}"
  action        = "lambda:InvokeFunction"
  function_name = data.aws_lambda_function.auth_redeem.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.api.execution_arn}/*/POST/api/auth/redeem"
}

resource "aws_lambda_permission" "authorizer" {
  statement_id  = "AllowHttpApiAuthorizer-${aws_apigatewayv2_api.api.id}"
  action        = "lambda:InvokeFunction"
  function_name = data.aws_lambda_function.authorizer.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.api.execution_arn}/authorizers/${aws_apigatewayv2_authorizer.session.id}"
}

# --- Published endpoint -----------------------------------------------------------

resource "aws_ssm_parameter" "api_endpoint" {
  name        = "/llm-arena/api_endpoint"
  description = "Base URL of the llm-arena-api HTTP API (no trailing slash)."
  type        = "String"
  value       = aws_apigatewayv2_api.api.api_endpoint
  overwrite   = true
}
