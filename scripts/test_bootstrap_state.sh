#!/usr/bin/env bash
# Tests for bootstrap_state.sh using a stubbed `aws` on PATH.
# Scenarios: bucket exists (no create), 404 (create), 403 (fail, no create).
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT="${HERE}/bootstrap_state.sh"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

mkdir -p "$TMP/bin"
cat > "$TMP/bin/aws" <<'STUB'
#!/usr/bin/env bash
# Records every invocation; head-bucket behaviour is driven by HEAD_MODE.
echo "$*" >> "$AWS_CALL_LOG"
case "$1 $2" in
  "sts get-caller-identity") echo "123456789012" ;;
  "s3api head-bucket")
    case "$HEAD_MODE" in
      exists) exit 0 ;;
      404) echo "An error occurred (404) when calling the HeadBucket operation: Not Found" >&2; exit 254 ;;
      403) echo "An error occurred (403) when calling the HeadBucket operation: Forbidden" >&2; exit 254 ;;
    esac ;;
esac
exit 0
STUB
chmod +x "$TMP/bin/aws"

FAILS=0
check() { # description, condition-exit-code
  if [ "$2" -eq 0 ]; then echo "  ok   - $1"; else echo "  FAIL - $1"; FAILS=$((FAILS + 1)); fi
}

run_case() { # mode
  export HEAD_MODE="$1" AWS_CALL_LOG="$TMP/calls-$1.log"
  : > "$AWS_CALL_LOG"
  PATH="$TMP/bin:$PATH" bash "$SCRIPT" > "$TMP/out-$1.log" 2> "$TMP/err-$1.log"
  RC=$?
}

echo "case: bucket exists"
run_case exists
check "exits 0" "$RC"
grep -q 'create-bucket' "$TMP/calls-exists.log"; check "does not call create-bucket" $((! $? ))
grep -q 'put-bucket-policy' "$TMP/calls-exists.log"; check "applies bucket policy" $?

echo "case: 404"
run_case 404
check "exits 0" "$RC"
grep -q 'create-bucket' "$TMP/calls-404.log"; check "calls create-bucket" $?
grep -q 'put-bucket-policy' "$TMP/calls-404.log"; check "applies bucket policy" $?

echo "case: 403"
run_case 403
[ "$RC" -ne 0 ]; check "exits non-zero" $?
grep -q 'create-bucket' "$TMP/calls-403.log"; check "does not call create-bucket" $((! $? ))
grep -q 'put-bucket-' "$TMP/calls-403.log"; check "does not configure bucket" $((! $? ))
grep -q 'refusing to create' "$TMP/err-403.log"; check "prints clear error" $?

if [ "$FAILS" -eq 0 ]; then echo "ALL PASSED"; else echo "${FAILS} FAILED"; exit 1; fi
