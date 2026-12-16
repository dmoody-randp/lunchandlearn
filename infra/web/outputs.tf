output "web_url" {
  description = "Public URL of the UI; magic links are minted against this."
  value       = "https://${aws_cloudfront_distribution.web.domain_name}"
}

output "distribution_id" {
  description = "CloudFront distribution id (for cache invalidation after uploading the frontend)."
  value       = aws_cloudfront_distribution.web.id
}

output "site_bucket" {
  description = "S3 bucket the built frontend (frontend/dist) is synced to."
  value       = data.aws_s3_bucket.site.bucket
}
