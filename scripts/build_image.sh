#!/usr/bin/env bash
# Build + push the contestant harness image WITHOUT local docker.
#   Route 1 (default): CodeBuild project from infra/imagebuild (llm-arena-harness-build).
#   Route 2: if `docker` is present and BUILD_MODE=docker, build and push locally.
# Prints the pushed image digest (last line: "IMAGE_DIGEST=sha256:...").
set -euo pipefail

export AWS_DEFAULT_REGION="${AWS_DEFAULT_REGION:-us-east-1}" AWS_PAGER=""
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ACCT="$(aws sts get-caller-identity --query Account --output text)"
REPO="llm-arena-harness"
TAG="${IMAGE_TAG:-latest}"
HOST="${ACCT}.dkr.ecr.${AWS_DEFAULT_REGION}.amazonaws.com"

digest() {
  aws ecr describe-images --repository-name "$REPO" --image-ids "imageTag=${TAG}" \
    --query 'imageDetails[0].imageDigest' --output text
}

if [ "${BUILD_MODE:-codebuild}" = "docker" ] && command -v docker >/dev/null 2>&1; then
  aws ecr get-login-password | docker login --username AWS --password-stdin "$HOST"
  docker build -t "${HOST}/${REPO}:${TAG}" "$ROOT/harness"
  docker push "${HOST}/${REPO}:${TAG}"
  echo "IMAGE_DIGEST=$(digest)"
  exit 0
fi

PROJECT="llm-arena-harness-build"
BUCKET="llm-arena-imagebuild-${ACCT}"
KEY="harness-src.zip"
TMPZIP="$(mktemp -d)/harness-src.zip"

python3 - "$ROOT/harness" "$TMPZIP" <<'PY'
import os, sys, zipfile
src, out = sys.argv[1:3]
skip_dirs = {"__pycache__", ".pytest_cache", ".ruff_cache", ".venv", "tests", "arena-out"}
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for d, dirs, files in os.walk(src):
        dirs[:] = sorted(x for x in dirs if x not in skip_dirs)
        for f in sorted(files):
            if f.endswith(".pyc") or f == "README.md":
                continue
            p = os.path.join(d, f)
            z.write(p, os.path.relpath(p, src))
PY

aws s3 cp "$TMPZIP" "s3://${BUCKET}/${KEY}" --only-show-errors
BUILD_ID="$(aws codebuild start-build --project-name "$PROJECT" --query 'build.id' --output text)"
echo "CodeBuild started: ${BUILD_ID}"

while :; do
  STATUS="$(aws codebuild batch-get-builds --ids "$BUILD_ID" --query 'builds[0].buildStatus' --output text)"
  [ "$STATUS" != "IN_PROGRESS" ] && break
  sleep 10
done
echo "CodeBuild status: ${STATUS}"
if [ "$STATUS" != "SUCCEEDED" ]; then
  aws codebuild batch-get-builds --ids "$BUILD_ID" --query 'builds[0].phases[?phaseStatus==`FAILED`].contexts' --output json >&2 || true
  echo "Build failed; logs: /aws/codebuild/${PROJECT}" >&2
  exit 1
fi
echo "IMAGE_DIGEST=$(digest)"
