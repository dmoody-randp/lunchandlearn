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

if aws s3api head-bucket --bucket "$BUCKET" 2>/dev/null; then
  echo "Bucket already exists; ensuring configuration."
else
  echo "Creating bucket..."
  # us-east-1 must NOT specify a LocationConstraint.
  aws s3api create-bucket --bucket "$BUCKET" --region "$REGION" >/dev/null
  aws s3api wait bucket-exists --bucket "$BUCKET"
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

echo "State bucket ready: s3://${BUCKET}"
