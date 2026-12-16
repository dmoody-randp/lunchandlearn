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
#   TF_PLAN_ONLY=1  run `terraform plan -detailed-exitcode` instead of apply (drift check); exits with the worst
#                   plan code across all stacks (1 = error beats 2 = changes pending, 0 = clean)
#   TF_VERSION      pinned terraform version to bootstrap (default 1.10.5); TF_GPG_VERIFY=auto|1|0 (default auto:
#                   verify HashiCorp's signature on SHA256SUMS when gpg is installed)
# Never prints magic tokens. Never commits state (state lives in S3).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
export AWS_DEFAULT_REGION="${AWS_DEFAULT_REGION:-us-east-1}" AWS_PAGER=""
REGION="$AWS_DEFAULT_REGION"
TF_MIN="1.10.0"
TF_VERSION="${TF_VERSION:-1.10.5}"

log() { printf '\n==> %s\n' "$*"; }

# shellcheck source=scripts/harness_src.sh
. "$ROOT/scripts/harness_src.sh"

# --- guards ------------------------------------------------------------------
if [ -n "${VITE_MOCK:-}" ]; then
  echo "REFUSING to deploy: VITE_MOCK is set in the environment (mock builds must never be deployed)." >&2
  exit 1
fi

ACCT="$(aws sts get-caller-identity --query Account --output text)"
echo "Account ${ACCT}, region ${REGION}"

# --- private scratch space (outputs are never written to predictable /tmp paths) -----------------------------------
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# --- terraform (pinned, checksum-verified) ----------------------------------------------------------------------
tf_installed_version() { # <binary> -> version on stdout ("" when it cannot run)
  "$1" version -json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["terraform_version"])' 2>/dev/null || true
}
# A binary is reusable only if the current user owns it, nobody else can write to it, and it is exactly TF_VERSION.
tf_binary_ok() { # <binary>
  local bin="$1" mode
  [ -f "$bin" ] && [ -x "$bin" ] && [ -O "$bin" ] || return 1
  mode="$(stat -c '%a' "$bin" 2>/dev/null || stat -f '%Lp' "$bin")"
  case "$mode" in *[2367][0-7]|*[0-7][2367]) return 1 ;; esac # group- or world-writable
  [ "$(tf_installed_version "$bin")" = "$TF_VERSION" ]
}
tf_verify_signature() { # <workdir containing SHA256SUMS> <release base url>
  local mode="${TF_GPG_VERIFY:-auto}"
  if [ "$mode" = "0" ] || { [ "$mode" = "auto" ] && ! command -v gpg >/dev/null 2>&1; }; then
    echo "NOTE: skipping GPG signature check of SHA256SUMS (gpg unavailable or TF_GPG_VERIFY=0); checksum still verified."
    return 0
  fi
  # HashiCorp release signing key (https://www.hashicorp.com/trust/security): pin the fingerprint, not the download.
  local dir="$1" fpr="C874011F0AB405110D02105534365D9472D7468F" home="$1/gnupg"
  mkdir -m 700 "$home"
  curl -fsSL -o "$dir/SHA256SUMS.sig" "$2/terraform_${TF_VERSION}_SHA256SUMS.sig"
  curl -fsSL -o "$dir/hashicorp.asc" "https://www.hashicorp.com/.well-known/pgp-key.txt"
  GNUPGHOME="$home" gpg --batch --quiet --import "$dir/hashicorp.asc"
  GNUPGHOME="$home" gpg --batch --with-colons --fingerprint 2>/dev/null | grep -q "^fpr:::::::::${fpr}:" \
    || { echo "ERROR: downloaded HashiCorp key does not have the pinned fingerprint" >&2; return 1; }
  GNUPGHOME="$home" gpg --batch --quiet --verify "$dir/SHA256SUMS.sig" "$dir/SHA256SUMS" \
    || { echo "ERROR: GPG signature of terraform SHA256SUMS is invalid" >&2; return 1; }
}
ensure_terraform() {
  local cache="${XDG_CACHE_HOME:-$HOME/.cache}/llm-arena/tf-bin/${TF_VERSION}"
  if tf_binary_ok "$cache/terraform"; then export PATH="$cache:$PATH"; return; fi
  local existing
  existing="$(command -v terraform 2>/dev/null || true)"
  if [ -n "$existing" ] && tf_binary_ok "$existing"; then return; fi

  mkdir -p -m 700 "$(dirname "$cache")"
  if [ -e "$cache" ] && [ ! -O "$cache" ]; then echo "ERROR: ${cache} exists but is not owned by you; refusing to use it" >&2; exit 1; fi
  local tmp os arch zip base
  tmp="$(mktemp -d "$(dirname "$cache")/dl.XXXXXX")"
  os="$(uname -s | tr '[:upper:]' '[:lower:]')"
  case "$(uname -m)" in x86_64|amd64) arch=amd64 ;; aarch64|arm64) arch=arm64 ;; *) echo "ERROR: unsupported arch $(uname -m)" >&2; exit 1 ;; esac
  zip="terraform_${TF_VERSION}_${os}_${arch}.zip"
  base="https://releases.hashicorp.com/terraform/${TF_VERSION}"
  echo "Downloading terraform ${TF_VERSION} (${os}/${arch}) and verifying its checksum"
  curl -fsSL -o "$tmp/$zip" "$base/$zip"
  curl -fsSL -o "$tmp/SHA256SUMS" "$base/terraform_${TF_VERSION}_SHA256SUMS"
  if ! tf_verify_signature "$tmp" "$base"; then rm -rf "$tmp"; exit 1; fi
  if ! ( cd "$tmp" && grep -F " ${zip}" SHA256SUMS | sha256sum -c - >/dev/null 2>&1 ); then
    echo "ERROR: SHA-256 of ${zip} does not match HashiCorp's SHA256SUMS; refusing to install" >&2
    rm -rf "$tmp"
    exit 1
  fi
  mkdir -p "$tmp/bin"
  unzip -o -q "$tmp/$zip" terraform -d "$tmp/bin"
  chmod 755 "$tmp/bin/terraform"
  rm -rf "$cache"
  mv "$tmp/bin" "$cache"
  rm -rf "$tmp"
  tf_binary_ok "$cache/terraform" || { echo "ERROR: installed terraform is not version ${TF_VERSION}" >&2; exit 1; }
  export PATH="$cache:$PATH"
}
ensure_terraform
terraform version | head -1

PLAN_WORST=0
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
    local rc=0 out="$WORK/tfplan-${stack}.txt"
    terraform plan -input=false -no-color -detailed-exitcode >"$out" 2>&1 || rc=$?
    tail -5 "$out"
    echo "plan exit code for ${stack}: ${rc} (0 = no changes, 2 = changes pending, 1 = error)"
    # Worst wins: any error (1, or anything unexpected) beats pending changes (2), which beats clean (0).
    case "$rc" in
      0) ;;
      2) [ "$PLAN_WORST" -eq 1 ] || PLAN_WORST=2 ;;
      *) PLAN_WORST=1 ;;
    esac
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
if [ -n "${TF_PLAN_ONLY:-}" ]; then
  echo "plan-only result: ${PLAN_WORST} (0 = no drift, 2 = changes pending, 1 = error)"
  exit "$PLAN_WORST"
fi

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
  SRC_HASH="$(harness_src_hash "$ROOT")" # same file list/exclusions as the zip build_image.sh uploads
  CUR_HASH="$(aws ecr describe-images --repository-name llm-arena-harness --image-ids imageTag=latest \
    --query 'imageDetails[0].imageTags' --output text 2>/dev/null | tr '\t' '\n' | grep '^src-' | head -1 || true)"
  if [ -z "${FORCE_IMAGE:-}" ] && [ "$CUR_HASH" = "src-${SRC_HASH}" ]; then
    echo "Image already built from this harness source (${CUR_HASH}); skipping (FORCE_IMAGE=1 to rebuild)."
  else
    IMAGE_TAG=latest bash scripts/build_image.sh | tee "$WORK/build_image.out"
    DIGEST="$(sed -n 's/^IMAGE_DIGEST=//p' "$WORK/build_image.out" | tail -1)"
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

  # Order matters so live clients never see a 404 on an asset: (1) new hashed assets (additive), (2) index.html which
  # references them, (3) invalidate, (4) only then delete stale assets/files.
  log "upload to s3://${SITE_BUCKET}"
  # Hashed assets are immutable; everything else (index.html) must always revalidate.
  aws s3 sync frontend/dist/assets "s3://${SITE_BUCKET}/assets" --only-show-errors \
    --cache-control "public, max-age=31536000, immutable"
  aws s3 sync frontend/dist "s3://${SITE_BUCKET}" --only-show-errors \
    --exclude "assets/*" --exclude "index.html" --cache-control "no-cache"
  aws s3 cp frontend/dist/index.html "s3://${SITE_BUCKET}/index.html" --only-show-errors \
    --cache-control "no-cache" --content-type "text/html"
  aws s3api head-object --bucket "$SITE_BUCKET" --key index.html \
    --query '{ContentType:ContentType,CacheControl:CacheControl}' --output json

  log "CloudFront invalidation (${DIST_ID})"
  INV="$(aws cloudfront create-invalidation --distribution-id "$DIST_ID" --paths '/*' --query 'Invalidation.Id' --output text)"
  aws cloudfront wait invalidation-completed --distribution-id "$DIST_ID" --id "$INV"
  echo "Invalidation ${INV} completed"

  log "remove stale assets from s3://${SITE_BUCKET}"
  aws s3 sync frontend/dist/assets "s3://${SITE_BUCKET}/assets" --delete --only-show-errors \
    --cache-control "public, max-age=31536000, immutable"
  aws s3 sync frontend/dist "s3://${SITE_BUCKET}" --delete --only-show-errors \
    --exclude "assets/*" --cache-control "no-cache"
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
