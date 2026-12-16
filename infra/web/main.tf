data "aws_caller_identity" "current" {}

locals {
  site_bucket = "${var.prefix}-web-${data.aws_caller_identity.current.account_id}"

  # /llm-arena/api_endpoint is the HTTP API invoke URL (e.g. https://abc123.execute-api.us-east-1.amazonaws.com,
  # possibly with a trailing slash). CloudFront wants just the host name.
  api_endpoint = trimspace(data.aws_ssm_parameter.api_endpoint.value)
  api_domain   = regex("^(?:https?://)?([^/]+)", local.api_endpoint)[0]

  s3_origin_id  = "site-s3"
  api_origin_id = "http-api"
}

# The site bucket is created (private, SSE-S3, public access blocked, no bucket policy) by infra/foundation;
# this stack only looks it up and owns its bucket policy (aws_s3_bucket_policy.site below).
data "aws_s3_bucket" "site" {
  bucket = local.site_bucket
}

# Written by infra/api.
data "aws_ssm_parameter" "api_endpoint" {
  name = "/${var.prefix}/api_endpoint"
}

# AWS managed policies.
data "aws_cloudfront_cache_policy" "optimized" {
  name = "Managed-CachingOptimized"
}

data "aws_cloudfront_cache_policy" "disabled" {
  name = "Managed-CachingDisabled"
}

# Forwards every viewer header (including Authorization) except Host, which would
# break API Gateway's routing if it carried the CloudFront domain name.
data "aws_cloudfront_origin_request_policy" "all_viewer_except_host" {
  name = "Managed-AllViewerExceptHostHeader"
}

resource "aws_cloudfront_origin_access_control" "site" {
  name                              = "${var.prefix}-web-oac"
  description                       = "OAC for the ${var.prefix} site bucket"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

resource "aws_cloudfront_response_headers_policy" "security" {
  name    = "${var.prefix}-security-headers"
  comment = "Security headers for the LLM Arena UI"

  security_headers_config {
    strict_transport_security {
      access_control_max_age_sec = 63072000
      include_subdomains         = true
      preload                    = true
      override                   = true
    }
    content_type_options {
      override = true
    }
    frame_options {
      frame_option = "DENY"
      override     = true
    }
    referrer_policy {
      referrer_policy = "no-referrer"
      override        = true
    }
    xss_protection {
      mode_block = true
      protection = true
      override   = true
    }
    content_security_policy {
      # The SPA only talks to its own origin (/api/*); React sets inline style attributes.
      content_security_policy = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
      override                = true
    }
  }
}

# SPA fallback for the static site ONLY (default behavior). A distribution-wide
# custom_error_response would also rewrite /api/* 403/404 into index.html, so rewrite
# extension-less viewer paths to /index.html here instead (the app itself routes on the
# URL hash, so this only matters for hand-typed paths like /arena).
resource "aws_cloudfront_function" "spa_fallback" {
  name    = "${var.prefix}-spa-fallback"
  runtime = "cloudfront-js-2.0"
  comment = "Rewrite extension-less paths to /index.html (default behavior only)"
  publish = true
  code    = <<-JS
    function handler(event) {
      var request = event.request;
      var uri = request.uri;
      var last = uri.substring(uri.lastIndexOf('/') + 1);
      if (last.indexOf('.') === -1) {
        request.uri = '/index.html';
      }
      return request;
    }
  JS
}

resource "aws_cloudfront_distribution" "web" {
  enabled             = true
  comment             = "${var.prefix} web UI + /api proxy"
  default_root_object = "index.html"
  price_class         = var.price_class
  http_version        = "http2and3"
  is_ipv6_enabled     = true

  # Static site: private S3 bucket reached through Origin Access Control.
  origin {
    origin_id                = local.s3_origin_id
    domain_name              = data.aws_s3_bucket.site.bucket_regional_domain_name
    origin_access_control_id = aws_cloudfront_origin_access_control.site.id
  }

  # HTTP API (API Gateway) behind /api/*.
  origin {
    origin_id   = local.api_origin_id
    domain_name = local.api_domain

    custom_origin_config {
      http_port              = 80
      https_port             = 443
      origin_protocol_policy = "https-only"
      origin_ssl_protocols   = ["TLSv1.2"]
    }
  }

  default_cache_behavior {
    target_origin_id           = local.s3_origin_id
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD", "OPTIONS"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    cache_policy_id            = data.aws_cloudfront_cache_policy.optimized.id
    response_headers_policy_id = aws_cloudfront_response_headers_policy.security.id

    function_association {
      event_type   = "viewer-request"
      function_arn = aws_cloudfront_function.spa_fallback.arn
    }
  }

  ordered_cache_behavior {
    path_pattern               = "/api/*"
    target_origin_id           = local.api_origin_id
    viewer_protocol_policy     = "https-only"
    allowed_methods            = ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    cache_policy_id            = data.aws_cloudfront_cache_policy.disabled.id
    origin_request_policy_id   = data.aws_cloudfront_origin_request_policy.all_viewer_except_host.id
    response_headers_policy_id = aws_cloudfront_response_headers_policy.security.id
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  viewer_certificate {
    cloudfront_default_certificate = true
  }
}

# Only this distribution may read the site bucket (OAC).
data "aws_iam_policy_document" "site_bucket" {
  statement {
    sid       = "AllowCloudFrontOAC"
    effect    = "Allow"
    actions   = ["s3:GetObject"]
    resources = ["${data.aws_s3_bucket.site.arn}/*"]

    principals {
      type        = "Service"
      identifiers = ["cloudfront.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "AWS:SourceArn"
      values   = [aws_cloudfront_distribution.web.arn]
    }
  }
}

resource "aws_s3_bucket_policy" "site" {
  bucket = data.aws_s3_bucket.site.id
  policy = data.aws_iam_policy_document.site_bucket.json
}

resource "aws_ssm_parameter" "web_url" {
  name        = "/${var.prefix}/web_url"
  description = "Public URL of the LLM Arena UI (CloudFront)"
  type        = "String"
  value       = "https://${aws_cloudfront_distribution.web.domain_name}"
  overwrite   = true
}
