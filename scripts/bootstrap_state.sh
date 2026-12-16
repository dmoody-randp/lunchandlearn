#!/usr/bin/env bash
# Idempotently create the Terraform remote-state bucket for LLM Arena.
#   bucket: llm-arena-tfstate-<account_id>   region: us-east-1
# Safe to re-run: every step is a no-op if already applied.
set -euo pipefail

REGION="us-east-1"
export AWS_DEFAULT_REGION="$REGION"
export AWS_PAGER=""

ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
BUCKET="llm-arena-tfstate-${ACCOUNT_ID}"

echo "Account: ${ACCOUNT_ID}"
echo "Bucket:  ${BUCKET} (${REGION})"

# Only create the bucket on a definitive "does not exist" answer. Any other
# failure (403 = exists but not ours / no access, throttling, network...) must
# NOT fall through to create-bucket.
set +e
HEAD_OUT="$(aws s3api head-bucket --bucket "$BUCKET" 2>&1)"
HEAD_RC=$?
set -e

if [ "$HEAD_RC" -eq 0 ]; then
  echo "Bucket already exists; ensuring configuration."
elif printf '%s' "$HEAD_OUT" | grep -qE '\(404\)|NoSuchBucket|Not Found'; then
  echo "Creating bucket..."
  # us-east-1 must NOT specify a LocationConstraint.
  aws s3api create-bucket --bucket "$BUCKET" --region "$REGION" >/dev/null
  aws s3api wait bucket-exists --bucket "$BUCKET"
else
  echo "ERROR: head-bucket on ${BUCKET} failed and the bucket is not confirmed missing; refusing to create." >&2
  echo "       (403/Forbidden usually means the name is owned by another account or access is denied.)" >&2
  echo "       aws said: ${HEAD_OUT}" >&2
  exit 1
fi

aws s3api put-bucket-versioning --bucket "$BUCKET" \
  --versioning-configuration Status=Enabled

aws s3api put-bucket-encryption --bucket "$BUCKET" \
  --server-side-encryption-configuration \
  '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'

aws s3api put-public-access-block --bucket "$BUCKET" \
  --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true

aws s3api put-bucket-tagging --bucket "$BUCKET" \
  --tagging 'TagSet=[{Key=project,Value=llm-arena}]'

# Deny any non-TLS access to the state bucket (put-bucket-policy replaces the
# policy document, so re-running is idempotent).
POLICY="$(cat <<JSON
{"Version":"2012-10-17","Statement":[{"Sid":"DenyInsecureTransport","Effect":"Deny","Principal":"*","Action":"s3:*","Resource":["arn:aws:s3:::${BUCKET}","arn:aws:s3:::${BUCKET}/*"],"Condition":{"Bool":{"aws:SecureTransport":"false"}}}]}
JSON
)"
aws s3api put-bucket-policy --bucket "$BUCKET" --policy "$POLICY"

echo "State bucket ready: s3://${BUCKET}"
