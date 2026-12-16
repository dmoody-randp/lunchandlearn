# infra/web — CloudFront for the UI and the /api proxy

Terraform (`>= 1.6`, `hashicorp/aws ~> 5.0`, empty `backend "s3" {}` configured by `scripts/deploy.sh`).

Creates:

- CloudFront distribution (default root object `index.html`, default `*.cloudfront.net` certificate, HTTPS redirect).
  - Default behavior → S3 origin `llm-arena-web-<account_id>` via **Origin Access Control** (SigV4), `Managed-CachingOptimized`.
  - `/api/*` → custom origin = host of the HTTP API from SSM `/llm-arena/api_endpoint` (https-only). All HTTP methods,
    `Managed-CachingDisabled`, origin request policy `Managed-AllViewerExceptHostHeader`, so the `Authorization`
    header reaches the API Gateway authorizer while `Host` stays the API's own.
- Response headers policy on both behaviors: HSTS, nosniff, X-Frame-Options DENY, no-referrer, XSS protection, CSP
  (`default-src 'self'`; same-origin API only).
- S3 bucket policy allowing `s3:GetObject` only to this distribution (`AWS:SourceArn`).
- SSM parameter `/llm-arena/web_url` (`https://<distribution domain>`), `overwrite = true`.

Prerequisites (other stacks): the bucket `llm-arena-web-<account_id>` (foundation) and SSM `/llm-arena/api_endpoint`
(api stack) must exist, so apply order is foundation → … → api → web. The stack only *reads* the bucket; it adds its policy.

Outputs: `web_url`, `distribution_id` (for `aws cloudfront create-invalidation`), `site_bucket`.

```bash
terraform init -backend=false && terraform validate   # offline checks
```
