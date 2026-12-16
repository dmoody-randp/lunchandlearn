#!/usr/bin/env bash
# Guard tests for deploy.sh / build_image.sh / harness_src.sh using stubbed aws, terraform, npm, node and curl.
# No network, no AWS, no real terraform. Scenarios:
#   deploy.sh   VITE_MOCK refusal happens BEFORE any aws call; TF_PLAN_ONLY exit-code propagation (worst wins);
#               plan outputs go to mktemp (nothing predictable in /tmp); terraform bootstrap (checksum verified,
#               fail closed on mismatch, per-user dir, cached binary reused, wrong-version binary not reused);
#               frontend upload order: assets -> index.html -> invalidation -> delete stale
#   build_image IMAGE_TAG != latest rejected; non-SUCCEEDED prints the log group and exits non-zero; polling is
#               bounded; the source zip is built from git-tracked files minus the exclusion list shared with
#               deploy.sh's SRC_HASH
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REAL_ROOT="$(cd "$HERE/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

FAILS=0
check() { # description, condition-exit-code
  if [ "$2" -eq 0 ]; then echo "  ok   - $1"; else echo "  FAIL - $1"; FAILS=$((FAILS + 1)); fi
}
neg() { if "$@"; then return 1; else return 0; fi; }

# ---------------------------------------------------------------- stubs -------------------------------------------
BIN="$TMP/bin"
mkdir -p "$BIN"
cat > "$BIN/aws" <<'STUB'
#!/usr/bin/env bash
echo "$*" >> "$AWS_CALL_LOG"
if [ -n "${AWS_FAIL_ON_CALL:-}" ]; then echo "STUB aws called but must not be: $*" >&2; exit 99; fi
case "$1 $2" in
  "sts get-caller-identity") echo "123456789012" ;;
  "codebuild start-build") echo "llm-arena-harness-build:build-1" ;;
  "codebuild batch-get-builds")
    case "$*" in *buildStatus*) echo "${CB_STATUS:-SUCCEEDED}" ;; *) echo "[]" ;; esac ;;
  "cloudfront create-invalidation") echo "INV123" ;;
  "ecr describe-images") echo "sha256:abc123" ;;
  "ssm get-parameter") echo "https://api.example" ;;
  "s3 cp") if [ -n "${CAPTURE_ZIP:-}" ]; then cp "$3" "$CAPTURE_ZIP"; fi ;;
esac
exit 0
STUB
cat > "$BIN/terraform" <<'STUB'
#!/usr/bin/env bash
# Stub: `plan` exit code comes from PLAN_RC_<stack> (stack = basename of the cwd); everything else succeeds.
[ "${1:-}" = "-chdir=${1#-chdir=}" ] && [ "${1#-chdir=}" != "$1" ] && shift 1 && STACKDIR="$(basename "$1")" && shift 1
case "${1:-}" in
  version)
    if [ "${2:-}" = "-json" ]; then echo "{\"terraform_version\": \"${STUB_TF_VERSION:-1.10.5}\"}"; else echo "Terraform v${STUB_TF_VERSION:-1.10.5}"; fi ;;
  plan) stack="$(basename "$PWD")"; echo "$stack" >> "$TF_PLAN_LOG"; var="PLAN_RC_${stack}"; echo "plan for $stack"; exit "${!var:-0}" ;;
  output) echo "stub-${STACKDIR:-x}-${3:-x}" ;;
esac
exit 0
STUB
cat > "$BIN/npm" <<'STUB'
#!/usr/bin/env bash
# `npm run build:prod` produces a tiny dist; `npm ci` is a no-op.
if [ "${1:-}" = "run" ]; then mkdir -p dist/assets; echo '<div id="root"></div><script src="./assets/app-NEW.js"></script>' > dist/index.html; echo 'x' > dist/assets/app-NEW.js; echo i > dist/favicon.svg; fi
exit 0
STUB
cat > "$BIN/node" <<'STUB'
#!/usr/bin/env bash
exit 0
STUB
cat > "$BIN/curl" <<'STUB'
#!/usr/bin/env bash
# Serves $FAKE_DL/{tf.zip,SUMS} for terraform release URLs; logs every call.
echo "$*" >> "$CURL_LOG"
out=""; url=""
while [ $# -gt 0 ]; do case "$1" in -o) out="$2"; shift 2 ;; -*) shift ;; *) url="$1"; shift ;; esac; done
case "$url" in
  *.zip) cp "$FAKE_DL/tf.zip" "$out" ;;
  *SHA256SUMS) cp "$FAKE_DL/SUMS" "$out" ;;
  *) echo "unexpected url $url" >&2; exit 22 ;;
esac
STUB
chmod +x "$BIN"/*

: > "$TMP/aws.log"
export AWS_CALL_LOG="$TMP/aws.log" TF_PLAN_LOG="$TMP/tfplan.log" CURL_LOG="$TMP/curl.log"
unset VITE_MOCK TF_PLAN_ONLY SKIP_INFRA SKIP_IMAGE SKIP_SEED SKIP_WEB SKIP_SMOKE FORCE_IMAGE IMAGE_TAG BUILD_MODE

# A throw-away copy of the repo layout so deploy.sh's ROOT-relative work (frontend/dist ...) never touches the real tree.
FAKEROOT="$TMP/root"
mkdir -p "$FAKEROOT/scripts" "$FAKEROOT/frontend/scripts" "$FAKEROOT/infra"
cp "$HERE"/deploy.sh "$HERE"/bootstrap_state.sh "$HERE"/harness_src.sh "$FAKEROOT/scripts/"
echo "// stub" > "$FAKEROOT/frontend/scripts/assert-not-mock.mjs"
for s in foundation imagebuild auth orchestration api web; do mkdir -p "$FAKEROOT/infra/$s"; done

run_deploy() { # extra env assignments are passed through the environment of the caller
  : > "$AWS_CALL_LOG"; : > "$TF_PLAN_LOG"
  mkdir -p "$TMP/home" "$TMP/tmpdir"
  HOME="$TMP/home" TMPDIR="$TMP/tmpdir" PATH="$BIN:$PATH" bash "$FAKEROOT/scripts/deploy.sh" > "$TMP/deploy.out" 2> "$TMP/deploy.err"
  RC=$?
}

# ---------------------------------------------------------------- deploy: VITE_MOCK guard ---------------------------
echo "case: VITE_MOCK=1 is refused before any aws call"
VITE_MOCK=1 AWS_FAIL_ON_CALL=1 run_deploy
[ "$RC" -ne 0 ]; check "exits non-zero" $?
grep -q 'REFUSING' "$TMP/deploy.err"; check "prints the REFUSING message" $?
[ ! -s "$AWS_CALL_LOG" ]; check "no aws invocation at all" $?

# ---------------------------------------------------------------- deploy: TF_PLAN_ONLY rc propagation --------------
plan_case() { # description expected-rc [VAR=val ...]
  local desc="$1" want="$2"; shift 2
  echo "case: TF_PLAN_ONLY, ${desc}"
  env "$@" TF_PLAN_ONLY=1 bash -c "$(declare -f run_deploy); BIN='$BIN' TMP='$TMP' FAKEROOT='$FAKEROOT' AWS_CALL_LOG='$AWS_CALL_LOG' TF_PLAN_LOG='$TF_PLAN_LOG' run_deploy; exit \$RC"
  RC=$?
  [ "$RC" -eq "$want" ]; check "exit code ${want} (got ${RC})" $?
  [ "$(wc -l < "$TF_PLAN_LOG")" -eq 6 ]; check "all 6 stacks were planned (errors do not stop the run)" $?
}
plan_case "no drift" 0
plan_case "drift in one stack" 2 PLAN_RC_api=2
plan_case "error beats drift (error later)" 1 PLAN_RC_foundation=2 PLAN_RC_web=1
plan_case "error beats drift (error first)" 1 PLAN_RC_foundation=1 PLAN_RC_web=2
plan_case "unexpected plan rc is an error" 1 PLAN_RC_auth=3

echo "case: plan output goes to mktemp, not predictable /tmp paths"
run_deploy_env() { TF_PLAN_ONLY=1 run_deploy; }
before="$(ls /tmp/tfplan-*.txt /tmp/build_image.out /tmp/tf-bin 2>/dev/null | wc -l)"
run_deploy_env
after="$(ls /tmp/tfplan-*.txt /tmp/build_image.out /tmp/tf-bin 2>/dev/null | wc -l)"
[ "$before" -eq "$after" ]; check "no new /tmp/tfplan-*.txt, /tmp/build_image.out or /tmp/tf-bin" $?
[ -z "$(ls -A "$TMP/tmpdir")" ]; check "scratch dir under TMPDIR is cleaned up on exit" $?
neg grep -nE '/tmp/(tfplan|build_image|tf-bin)' "$HERE/deploy.sh" >/dev/null; check "deploy.sh has no hard-coded /tmp output paths" $?

# ---------------------------------------------------------------- deploy: terraform bootstrap ----------------------
echo "case: terraform bootstrap (checksum verified, per-user dir)"
export TF_VERSION=1.10.99 TF_GPG_VERIFY=0   # a version no real system terraform can match
OSN="$(uname -s | tr '[:upper:]' '[:lower:]')"; case "$(uname -m)" in x86_64|amd64) ARCH=amd64 ;; *) ARCH=arm64 ;; esac
ZIPNAME="terraform_${TF_VERSION}_${OSN}_${ARCH}.zip"
export FAKE_DL="$TMP/dl"; mkdir -p "$FAKE_DL" "$TMP/zsrc"
printf '#!/usr/bin/env bash\nif [ "$1" = version ]; then echo "{\\"terraform_version\\": \\"%s\\"}"; fi\nexit 0\n' "$TF_VERSION" > "$TMP/zsrc/terraform"
python3 - "$TMP/zsrc/terraform" "$FAKE_DL/tf.zip" <<'PY'
import sys, zipfile
with zipfile.ZipFile(sys.argv[2], "w") as z:
    z.write(sys.argv[1], "terraform")
PY
GOOD_SHA="$(sha256sum "$FAKE_DL/tf.zip" | cut -d' ' -f1)"
printf '%s  %s\n%s  other_file.zip\n' "$GOOD_SHA" "$ZIPNAME" "$(printf 'x' | sha256sum | cut -d' ' -f1)" > "$FAKE_DL/SUMS"
CACHE_BIN="$TMP/home/.cache/llm-arena/tf-bin/${TF_VERSION}/terraform"
tf_boot() { : > "$CURL_LOG"; SKIP_INFRA=1 TF_PLAN_ONLY=1 run_deploy; }

rm -rf "$TMP/home"
tf_boot
[ "$RC" -eq 0 ]; check "good checksum: bootstrap succeeds (rc=$RC)" $?
[ -x "$CACHE_BIN" ]; check "installed under \$HOME/.cache/llm-arena/tf-bin/<version>" $?
[ -O "$CACHE_BIN" ]; check "installed binary is owned by the current user" $?
tf_boot
[ "$RC" -eq 0 ] && [ ! -s "$CURL_LOG" ]; check "second run reuses the cached binary (no download)" $?

rm -rf "$TMP/home"
printf '%s  %s\n' "$(printf 'tampered' | sha256sum | cut -d' ' -f1)" "$ZIPNAME" > "$FAKE_DL/SUMS"
tf_boot
[ "$RC" -ne 0 ]; check "checksum mismatch: fails closed (rc=$RC)" $?
grep -q 'does not match' "$TMP/deploy.err"; check "mismatch prints a clear error" $?
[ ! -e "$CACHE_BIN" ]; check "mismatch: nothing installed" $?
[ -z "$(find "$TMP/home/.cache/llm-arena/tf-bin" -mindepth 1 -maxdepth 1 2>/dev/null)" ]; check "mismatch: download dir cleaned up" $?

rm -rf "$TMP/home"
printf '%s  other_file.zip\n' "$GOOD_SHA" > "$FAKE_DL/SUMS"
tf_boot
[ "$RC" -ne 0 ] && [ ! -e "$CACHE_BIN" ]; check "zip missing from SHA256SUMS: fails closed" $?

echo "case: PATH terraform with the wrong version is not reused"
rm -rf "$TMP/home"
printf '%s  %s\n' "$GOOD_SHA" "$ZIPNAME" > "$FAKE_DL/SUMS"
STUB_TF_VERSION=1.9.0 tf_boot   # the stub on PATH reports 1.9.0, not the pinned version
[ "$RC" -eq 0 ] && [ -x "$CACHE_BIN" ] && [ -s "$CURL_LOG" ]; check "downloads the pinned version instead" $?
unset TF_VERSION TF_GPG_VERIFY

# ---------------------------------------------------------------- deploy: frontend upload order --------------------
echo "case: frontend upload order"
rm -rf "$TMP/home"
SKIP_INFRA=1 SKIP_IMAGE=1 SKIP_SEED=1 SKIP_SMOKE=1 run_deploy
[ "$RC" -eq 0 ]; check "deploy (web only) succeeds (rc=$RC)" $?
line() { grep -nE "$1" "$AWS_CALL_LOG" | head -1 | cut -d: -f1; }
A="$(grep -nE '^s3 sync frontend/dist/assets ' "$AWS_CALL_LOG" | grep -v -- '--delete' | head -1 | cut -d: -f1)"
I="$(line '^s3 cp frontend/dist/index.html ')"
V="$(line '^cloudfront create-invalidation')"
W="$(line '^cloudfront wait invalidation-completed')"
D="$(line '[-][-]delete')"
[ -n "$A" ] && [ -n "$I" ] && [ -n "$V" ] && [ -n "$W" ] && [ -n "$D" ]; check "all upload steps were invoked (assets=$A index=$I inv=$V wait=$W delete=$D)" $?
[ "${A:-99}" -lt "${I:-0}" ]; check "new assets uploaded before index.html" $?
[ "${I:-99}" -lt "${V:-0}" ]; check "index.html uploaded before the invalidation" $?
[ "${W:-99}" -lt "${D:-0}" ]; check "stale assets are deleted only after the invalidation completed" $?
[ "$(grep -c -- '--delete' "$AWS_CALL_LOG")" -eq 2 ] && [ "$(grep -n -- '--delete' "$AWS_CALL_LOG" | head -1 | cut -d: -f1)" -gt "${W:-99}" ]; check "no --delete anywhere before the cleanup stage" $?

# ---------------------------------------------------------------- build_image.sh -----------------------------------
# A scratch git repo with a harness/ fixture so the zip/hash behaviour can be asserted on exact contents.
REPO="$TMP/repo"
mkdir -p "$REPO/scripts" "$REPO/harness/arena_harness" "$REPO/harness/tests" "$REPO/harness/arena_harness/__pycache__"
cp "$HERE/build_image.sh" "$HERE/harness_src.sh" "$REPO/scripts/"
(
  cd "$REPO/harness" || exit 1
  echo FROM > Dockerfile; echo r > requirements.txt; echo m > arena_harness/cli.py; echo t > tests/test_x.py
  echo readme > README.md; echo SECRET=1 > .env; echo SECRET=2 > .env.production; echo k > server.pem; echo k > deploy.key
  echo c > arena_harness/x.pyc; echo c > arena_harness/__pycache__/y.pyc
  cd "$REPO" && git init -q . && git add -f -A harness scripts
  echo untracked > "$REPO/harness/arena_harness/untracked.py"
)
run_build() {
  : > "$AWS_CALL_LOG"; rm -f "$TMP/uploaded.zip"
  PATH="$BIN:$PATH" CAPTURE_ZIP="$TMP/uploaded.zip" bash "$REPO/scripts/build_image.sh" > "$TMP/build.out" 2> "$TMP/build.err"
  RC=$?
}

echo "case: build_image succeeds; zip = tracked files minus shared exclusions"
run_build
[ "$RC" -eq 0 ]; check "exits 0" $?
grep -q '^IMAGE_DIGEST=sha256:abc123' "$TMP/build.out"; check "prints IMAGE_DIGEST" $?
LISTING="$(unzip -Z1 "$TMP/uploaded.zip" 2>/dev/null | sort | tr '\n' ' ')"
[ "$LISTING" = "Dockerfile arena_harness/cli.py requirements.txt " ]; check "zip contains exactly Dockerfile, cli.py, requirements.txt (got: ${LISTING})" $?

echo "case: SRC_HASH shares the same list"
# shellcheck source=scripts/harness_src.sh
. "$REPO/scripts/harness_src.sh"
H0="$(harness_src_hash "$REPO")"
echo changed > "$REPO/harness/tests/test_x.py"; echo changed > "$REPO/harness/.env"; echo changed > "$REPO/harness/README.md"
echo untracked > "$REPO/harness/arena_harness/other_untracked.py"
[ "$(harness_src_hash "$REPO")" = "$H0" ]; check "excluded/untracked files do not change the hash" $?
echo changed > "$REPO/harness/arena_harness/cli.py"
[ "$(harness_src_hash "$REPO")" != "$H0" ]; check "a shipped file changes the hash" $?
echo m > "$REPO/harness/arena_harness/cli.py"
grep -q 'harness_src_hash' "$HERE/deploy.sh" && grep -q 'harness_src_files' "$HERE/build_image.sh"; check "deploy.sh and build_image.sh both use harness_src.sh" $?

echo "case: IMAGE_TAG != latest is rejected in CodeBuild mode"
IMAGE_TAG=v2 run_build
[ "$RC" -ne 0 ]; check "exits non-zero" $?
grep -q "IMAGE_TAG='v2'" "$TMP/build.err"; check "clear message names the tag" $?
neg grep -qE 'codebuild|^s3 cp' "$AWS_CALL_LOG"; check "no upload / build started" $?

echo "case: CodeBuild status FAILED"
CB_STATUS=FAILED run_build
[ "$RC" -ne 0 ]; check "exits non-zero" $?
grep -q '/aws/codebuild/llm-arena-harness-build' "$TMP/build.err"; check "prints the log group" $?
neg grep -q '^IMAGE_DIGEST=' "$TMP/build.out"; check "no IMAGE_DIGEST printed" $?

echo "case: CodeBuild stuck IN_PROGRESS (bounded polling)"
START=$SECONDS
CB_STATUS=IN_PROGRESS BUILD_POLL_S=1 BUILD_MAX_WAIT_S=2 run_build
[ "$RC" -ne 0 ] && [ $((SECONDS - START)) -lt 30 ]; check "gives up with non-zero after the max wait ($((SECONDS - START))s)" $?
grep -q 'IN_PROGRESS after 2s' "$TMP/build.err"; check "says it timed out and names the log group" $?
grep -q '^codebuild stop-build' "$AWS_CALL_LOG"; check "stops the runaway build" $?

if [ "$FAILS" -eq 0 ]; then echo "ALL PASSED"; else echo "${FAILS} FAILED"; exit 1; fi
