#!/usr/bin/env bash
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
SCRIPT="$ROOT/scripts/check-exception-review"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

make_gh() {
  cat > "$TMP/gh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
for argument in "$@"; do
  case $argument in repos/*) endpoint=$argument ;; esac
done
: "${endpoint:?missing endpoint}"
printf '%s\n' "$endpoint" >> "$GH_CALLS"
case $endpoint in
  */files) cat "$GH_FIXTURES/files" ;;
  */reviews) cat "$GH_FIXTURES/reviews" ;;
  */pulls/*) cat "$GH_FIXTURES/pr" ;;
  *) cat "$GH_FIXTURES/repository" ;;
esac
EOF
  chmod +x "$TMP/gh"
  mkdir -p "$TMP/responses"
}

write_response() {
  printf '%s\n' "$2" > "$TMP/responses/$1"
}

write_exceptions() {
  printf '%s\n' "$1" > "$TMP/.quality-exceptions.json"
}

run_checker() {
  GH_CALLS="$TMP/calls" GH_FIXTURES="$TMP/responses" PATH="$TMP:$PATH" \
    "$SCRIPT" acme/service 7 "$TMP" "$@"
}

expect_failure() {
  if run_checker >/dev/null 2>&1; then
    printf 'expected checker failure\n' >&2
    exit 1
  fi
}

make_gh
write_response repository '{"owner":{"login":"owner"}}'
write_response pr '{"head":{"sha":"0123456789abcdef0123456789abcdef01234567"}}'
write_exceptions '[{"approving_owner":"owner"}]'
write_response files '[{"filename":"src/lib.rs"}]'
write_response reviews 'not used'
: > "$TMP/calls"
run_checker
if grep -q '/reviews$' "$TMP/calls"; then
  printf 'unexpected review API call\n' >&2
  exit 1
fi
write_response files ''
: > "$TMP/calls"
expect_failure


write_response files '[{"filename":".quality-exceptions.json"}]'
write_response reviews '[]'
: > "$TMP/calls"
expect_failure

write_response reviews '[{"state":"APPROVED","commit_id":"abcdef0123456789abcdef0123456789abcdef01","user":{"login":"owner"}}]'
: > "$TMP/calls"
expect_failure

write_response reviews '[{"state":"APPROVED","commit_id":"0123456789abcdef0123456789abcdef01234567","user":{"login":"contributor"}}]'
: > "$TMP/calls"
expect_failure

write_response reviews '[{"state":"APPROVED","commit_id":"0123456789abcdef0123456789abcdef01234567","user":{"login":"owner"}},{"state":"CHANGES_REQUESTED","commit_id":"0123456789abcdef0123456789abcdef01234567","user":{"login":"owner"}}]'
: > "$TMP/calls"
expect_failure

write_response reviews '[{"state":"APPROVED","commit_id":"0123456789abcdef0123456789abcdef01234567","user":{"login":"owner"}}]'
write_exceptions '[{"approving_owner":"different-owner"}]'
: > "$TMP/calls"
expect_failure

write_exceptions '[{"approving_owner":"owner"}]'

write_response reviews '[{"state":"APPROVED","commit_id":"0123456789abcdef0123456789abcdef01234567","user":{"login":"owner"}}]'
: > "$TMP/calls"
run_checker

mkdir -p "$TMP/template"
printf '%s\n' '[{"approving_owner":"owner"}]' > "$TMP/template/.quality-exceptions.json"
write_response files '[{"filename":"template/.quality-exceptions.json"}]'
write_response reviews '[]'
if run_checker template/.quality-exceptions.json >/dev/null 2>&1; then
  echo 'template exception without owner approval passed' >&2
  exit 1
fi
write_response reviews '[{"state":"APPROVED","commit_id":"0123456789abcdef0123456789abcdef01234567","user":{"login":"owner"}}]'
run_checker template/.quality-exceptions.json
