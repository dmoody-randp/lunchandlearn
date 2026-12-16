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

# The CodeBuild project has its tag baked in at terraform time (infra/imagebuild var.image_tag, default "latest")
# and start-build is not told otherwise, so any other IMAGE_TAG would silently be ignored. Reject it.
if [ "$TAG" != "latest" ]; then
  echo "ERROR: IMAGE_TAG='${TAG}' is not supported in CodeBuild mode: the CodeBuild project pushes the tag fixed in infra/imagebuild (latest)." >&2
  echo "       Use IMAGE_TAG=latest (the default), or BUILD_MODE=docker with a local docker daemon." >&2
  exit 1
fi

PROJECT="llm-arena-harness-build"
BUCKET="llm-arena-imagebuild-${ACCT}"
KEY="harness-src.zip"
BUILD_POLL_S="${BUILD_POLL_S:-10}"
BUILD_MAX_WAIT_S="${BUILD_MAX_WAIT_S:-1800}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
TMPZIP="$WORK/harness-src.zip"

# Source zip = git-tracked harness files minus the exclusion list shared with deploy.sh's SRC_HASH.
# shellcheck source=scripts/harness_src.sh
. "$ROOT/scripts/harness_src.sh"
harness_src_files "$ROOT" | python3 -c '
import os, sys, zipfile
root, out = sys.argv[1:3]
names = [n for n in sys.stdin.buffer.read().split(b"\0") if n]
if not names:
    sys.exit("no harness source files found (is this a git checkout?)")
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for raw in names:
        name = raw.decode()
        z.write(os.path.join(root, name), os.path.relpath(name, "harness"))
' "$ROOT" "$TMPZIP"

aws s3 cp "$TMPZIP" "s3://${BUCKET}/${KEY}" --only-show-errors
BUILD_ID="$(aws codebuild start-build --project-name "$PROJECT" --query 'build.id' --output text)"
echo "CodeBuild started: ${BUILD_ID}"

WAITED=0
while :; do
  STATUS="$(aws codebuild batch-get-builds --ids "$BUILD_ID" --query 'builds[0].buildStatus' --output text)"
  [ "$STATUS" != "IN_PROGRESS" ] && break
  if [ "$WAITED" -ge "$BUILD_MAX_WAIT_S" ]; then
    echo "ERROR: CodeBuild ${BUILD_ID} still IN_PROGRESS after ${BUILD_MAX_WAIT_S}s; giving up (stopping the build). Logs: /aws/codebuild/${PROJECT}" >&2
    aws codebuild stop-build --id "$BUILD_ID" >/dev/null 2>&1 || true
    exit 1
  fi
  sleep "$BUILD_POLL_S"
  WAITED=$((WAITED + BUILD_POLL_S))
done
echo "CodeBuild status: ${STATUS}"
if [ "$STATUS" != "SUCCEEDED" ]; then
  aws codebuild batch-get-builds --ids "$BUILD_ID" --query 'builds[0].phases[?phaseStatus==`FAILED`].contexts' --output json >&2 || true
  echo "Build failed; logs: /aws/codebuild/${PROJECT}" >&2
  exit 1
fi
echo "IMAGE_DIGEST=$(digest)"
