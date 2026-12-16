#!/usr/bin/env bash
# Deploy the whole LLM Arena to the current AWS account (us-east-1). Idempotent: every step
# is safe to re-run. Order (SPEC section 11):
#   bootstrap_state -> foundation -> imagebuild -> auth -> orchestration -> api -> web
#   -> harness image -> seed tasks -> frontend upload -> CloudFront invalidation -> smoke test
#
# Env switches:
#   SKIP_INFRA=1    skip terraform applies          SKIP_IMAGE=1   skip the harness image build
#   FORCE_IMAGE=1   rebuild image even if unchanged SKIP_SEED=1    skip seed task load
#   SKIP_WEB=1      skip frontend build/upload      SKIP_SMOKE=1   skip scripts/smoke_test.py
#   TF_PLAN_ONLY=1  run `terraform plan -detailed-exitcode` instead of apply (drift check)
# Never prints magic tokens. Never commits state (state lives in S3).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
export AWS_DEFAULT_REGION="${AWS_DEFAULT_REGION:-us-east-1}" AWS_PAGER=""
REGION="$AWS_DEFAULT_REGION"
TF_MIN="1.10.0"
TF_VERSION="${TF_VERSION:-1.10.5}"

log() { printf '\n==> %s\n' "$*"; }

# --- guards ------------------------------------------------------------------
if [ -n "${VITE_MOCK:-}" ]; then
  echo "REFUSING to deploy: VITE_MOCK is set in the environment (mock builds must never be deployed)." >&2
  exit 1
fi

ACCT="$(aws sts get-caller-identity --query Account --output text)"
echo "Account ${ACCT}, region ${REGION}"

# --- terraform >= 1.10 ---------------------------------------------------------
ensure_terraform() {
  if command -v terraform >/dev/null 2>&1; then
    have="$(terraform version -json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["terraform_version"])' || echo 0)"
    if [ "$(printf '%s\n%s\n' "$TF_MIN" "$have" | sort -V | head -1)" = "$TF_MIN" ]; then return; fi
  fi
  local dir=/tmp/tf-bin
  if [ ! -x "$dir/terraform" ]; then
    echo "Downloading terraform ${TF_VERSION} to ${dir}"
    mkdir -p "$dir"
    curl -fsSL -o "$dir/tf.zip" "https://releases.hashicorp.com/terraform/${TF_VERSION}/terraform_${TF_VERSION}_linux_amd64.zip"
    unzip -o -q "$dir/tf.zip" -d "$dir"
  fi
  export PATH="$dir:$PATH"
}
ensure_terraform
terraform version | head -1

tf_stack() {
  local stack="$1"
  log "terraform $([ -n "${TF_PLAN_ONLY:-}" ] && echo plan || echo apply): infra/${stack}"
  pushd "infra/${stack}" >/dev/null
  terraform init -input=false -reconfigure \
    -backend-config="bucket=llm-arena-tfstate-${ACCT}" \
    -backend-config="key=${stack}/terraform.tfstate" \
    -backend-config="region=${REGION}" \
    -backend-config="use_lockfile=true" >/dev/null
  if [ -n "${TF_PLAN_ONLY:-}" ]; then
    local rc=0
    terraform plan -input=false -no-color -detailed-exitcode >/tmp/tfplan-"$stack".txt 2>&1 || rc=$?
    tail -5 /tmp/tfplan-"$stack".txt
    echo "plan exit code for ${stack}: ${rc} (0 = no changes, 2 = changes pending)"
  else
    terraform apply -auto-approve -input=false -no-color | tail -25
  fi
  popd >/dev/null
}

# --- 1. infrastructure ---------------------------------------------------------
if [ -z "${SKIP_INFRA:-}" ]; then
  log "bootstrap terraform state bucket"
  bash scripts/bootstrap_state.sh
  for s in foundation imagebuild auth orchestration api web; do tf_stack "$s"; done
fi
[ -n "${TF_PLAN_ONLY:-}" ] && exit 0

tfout() { terraform -chdir="infra/$1" output -raw "$2"; }
tf_init_quiet() {
  terraform -chdir="infra/$1" init -input=false -reconfigure \
    -backend-config="bucket=llm-arena-tfstate-${ACCT}" -backend-config="key=$1/terraform.tfstate" \
    -backend-config="region=${REGION}" -backend-config="use_lockfile=true" >/dev/null
}
tf_init_quiet web
WEB_URL="$(tfout web web_url)"
DIST_ID="$(tfout web distribution_id)"
SITE_BUCKET="$(tfout web site_bucket)"
ARTIFACTS_BUCKET="llm-arena-artifacts-${ACCT}"

# --- 2. harness image --------------------------------------------------------------
if [ -z "${SKIP_IMAGE:-}" ]; then
  log "harness image (CodeBuild; no local docker needed)"
  SRC_HASH="$(find harness -type f ! -path '*/__pycache__/*' ! -path '*/tests/*' ! -path '*/.venv/*' ! -name '*.pyc' ! -name README.md -print0 | sort -z | xargs -0 sha256sum | sha256sum | cut -c1-16)"
  CUR_HASH="$(aws ecr describe-images --repository-name llm-arena-harness --image-ids imageTag=latest \
    --query 'imageDetails[0].imageTags' --output text 2>/dev/null | tr '\t' '\n' | grep '^src-' | head -1 || true)"
  if [ -z "${FORCE_IMAGE:-}" ] && [ "$CUR_HASH" = "src-${SRC_HASH}" ]; then
    echo "Image already built from this harness source (${CUR_HASH}); skipping (FORCE_IMAGE=1 to rebuild)."
  else
    IMAGE_TAG=latest bash scripts/build_image.sh | tee /tmp/build_image.out
    DIGEST="$(sed -n 's/^IMAGE_DIGEST=//p' /tmp/build_image.out | tail -1)"
    # Record which source built :latest (a second tag on the same digest).
    MANIFEST="$(aws ecr batch-get-image --repository-name llm-arena-harness --image-ids imageDigest="$DIGEST" \
      --query 'images[0].imageManifest' --output text)"
    aws ecr put-image --repository-name llm-arena-harness --image-tag "src-${SRC_HASH}" --image-manifest "$MANIFEST" >/dev/null 2>&1 || true
  fi
  aws ecr describe-images --repository-name llm-arena-harness --image-ids imageTag=latest \
    --query 'imageDetails[0].{digest:imageDigest,pushed:imagePushedAt,tags:imageTags}' --output json
fi

# --- 3. seed tasks -------------------------------------------------------------------
if [ -z "${SKIP_SEED:-}" ]; then
  log "load seed tasks (real, non-dry-run)"
  python3 tasks-seed/load_seed.py --bucket "$ARTIFACTS_BUCKET" --region "$REGION" | tail -3
fi

# --- 4. frontend ---------------------------------------------------------------------
if [ -z "${SKIP_WEB:-}" ]; then
  log "frontend: npm ci + build:prod (never a mock build)"
  pushd frontend >/dev/null
  npm ci --no-audit --no-fund
  rm -rf dist
  npm run build:prod
  node scripts/assert-not-mock.mjs dist || { echo "REFUSING to deploy a mock build" >&2; exit 1; }
  popd >/dev/null
  # Belt and braces: the marker file must not exist, whatever the assert script did.
  if [ -e frontend/dist/.mock-build ]; then echo "REFUSING: frontend/dist/.mock-build exists" >&2; exit 1; fi

  log "upload to s3://${SITE_BUCKET}"
  # Hashed assets are immutable; everything else (index.html) must always revalidate.
  aws s3 sync frontend/dist/assets "s3://${SITE_BUCKET}/assets" --delete --only-show-errors \
    --cache-control "public, max-age=31536000, immutable"
  aws s3 sync frontend/dist "s3://${SITE_BUCKET}" --delete --only-show-errors \
    --exclude "assets/*" --cache-control "no-cache"
  aws s3api head-object --bucket "$SITE_BUCKET" --key index.html \
    --query '{ContentType:ContentType,CacheControl:CacheControl}' --output json

  log "CloudFront invalidation (${DIST_ID})"
  INV="$(aws cloudfront create-invalidation --distribution-id "$DIST_ID" --paths '/*' --query 'Invalidation.Id' --output text)"
  aws cloudfront wait invalidation-completed --distribution-id "$DIST_ID" --id "$INV"
  echo "Invalidation ${INV} completed"
fi

# --- 5. smoke test -----------------------------------------------------------------------
if [ -z "${SKIP_SMOKE:-}" ]; then
  log "smoke test against ${WEB_URL}"
  python3 scripts/smoke_test.py --base-url "$WEB_URL"
fi

log "DONE"
echo "CloudFront URL : ${WEB_URL}"
echo "API endpoint   : $(aws ssm get-parameter --name /llm-arena/api_endpoint --query Parameter.Value --output text)"
echo "Mint a link    : python3 backend/auth/mint_magic_link.py --base-url ${WEB_URL}"
