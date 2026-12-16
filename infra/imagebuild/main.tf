# Docker-less harness image build (B8): CodeBuild builds harness/ and pushes it to the
# ECR repo owned by infra/foundation. Driven by scripts/build_image.sh, which uploads the
# source zip to the source bucket below and starts a build.

data "aws_caller_identity" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id
  repo_name  = "${var.prefix}-harness"
  project    = "${var.prefix}-harness-build"
  source_key = "harness-src.zip"
  ecr_host   = "${local.account_id}.dkr.ecr.${var.region}.amazonaws.com"
}

data "aws_ecr_repository" "harness" {
  name = local.repo_name
}

resource "aws_s3_bucket" "source" {
  bucket = "${var.prefix}-imagebuild-${local.account_id}"
}

resource "aws_s3_bucket_public_access_block" "source" {
  bucket                  = aws_s3_bucket.source.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "source" {
  bucket = aws_s3_bucket.source.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "source" {
  bucket = aws_s3_bucket.source.id

  rule {
    id     = "expire"
    status = "Enabled"

    filter {}

    expiration {
      days = 7
    }
  }
}

resource "aws_cloudwatch_log_group" "build" {
  name              = "/aws/codebuild/${local.project}"
  retention_in_days = 14
}

data "aws_iam_policy_document" "assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["codebuild.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "build" {
  name               = "${local.project}-role"
  assume_role_policy = data.aws_iam_policy_document.assume.json
}

data "aws_iam_policy_document" "build" {
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.build.arn}:*"]
  }

  statement {
    sid       = "Source"
    actions   = ["s3:GetObject", "s3:GetObjectVersion"]
    resources = ["${aws_s3_bucket.source.arn}/*"]
  }

  statement {
    sid       = "EcrAuth"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }

  statement {
    sid = "EcrPush"
    actions = [
      "ecr:BatchCheckLayerAvailability",
      "ecr:BatchGetImage",
      "ecr:CompleteLayerUpload",
      "ecr:GetDownloadUrlForLayer",
      "ecr:InitiateLayerUpload",
      "ecr:PutImage",
      "ecr:UploadLayerPart",
      "ecr:DescribeImages",
    ]
    resources = [data.aws_ecr_repository.harness.arn]
  }
}

resource "aws_iam_role_policy" "build" {
  name   = "build"
  role   = aws_iam_role.build.id
  policy = data.aws_iam_policy_document.build.json
}

resource "aws_codebuild_project" "harness" {
  name          = local.project
  description   = "Builds harness/ and pushes ${local.repo_name}:${var.image_tag} (no local docker needed)"
  service_role  = aws_iam_role.build.arn
  build_timeout = 30

  source {
    type     = "S3"
    location = "${aws_s3_bucket.source.bucket}/${local.source_key}"

    buildspec = yamlencode({
      version = 0.2
      phases = {
        pre_build = {
          commands = [
            "aws ecr get-login-password --region ${var.region} | docker login --username AWS --password-stdin ${local.ecr_host}",
          ]
        }
        build = {
          commands = [
            "docker build --build-arg BASE_IMAGE=${var.base_image} -t ${local.ecr_host}/${local.repo_name}:${var.image_tag} .",
          ]
        }
        post_build = {
          commands = [
            "docker push ${local.ecr_host}/${local.repo_name}:${var.image_tag}",
            "aws ecr describe-images --repository-name ${local.repo_name} --image-ids imageTag=${var.image_tag} --region ${var.region} --query 'imageDetails[0].imageDigest' --output text",
          ]
        }
      }
    })
  }

  artifacts {
    type = "NO_ARTIFACTS"
  }

  environment {
    compute_type    = "BUILD_GENERAL1_SMALL"
    image           = "aws/codebuild/standard:7.0"
    type            = "LINUX_CONTAINER"
    privileged_mode = true
  }

  logs_config {
    cloudwatch_logs {
      group_name = aws_cloudwatch_log_group.build.name
    }
  }

  depends_on = [aws_iam_role_policy.build]
}
