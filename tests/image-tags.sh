#!/usr/bin/env bash
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
SCRIPT="$ROOT/scripts/image-tags"

assert_output() {
  local expected=$1
  shift
  local actual
  actual=$(LC_ALL=C.UTF-8 "$SCRIPT" "$@")
  [[ $actual == "$expected" ]] || {
    printf 'expected %q, got %q\n' "$expected" "$actual" >&2
    exit 1
  }
}

assert_rejected() {
  if LC_ALL=C.UTF-8 "$SCRIPT" "$@" >/dev/null 2>&1; then
    printf 'expected rejection: %s\n' "$*" >&2
    exit 1
  fi
}

SHA=0123456789abcdef0123456789abcdef01234567

assert_output $'main\nsha-0123456789abcdef0123456789abcdef01234567' push refs/heads/main "$SHA"
assert_output $'branch-release-1.2-0123456789abcdef0123456789abcdef01234567' workflow_dispatch 'refs/heads/Release/1.2' "$SHA"
assert_output $'branch-feature-fix-0123456789abcdef0123456789abcdef01234567' workflow_dispatch 'refs/heads/FEATURE!!! fix/é' "$SHA"
assert_output $'branch-f-x-0123456789abcdef0123456789abcdef01234567' workflow_dispatch $'refs/heads/FİX' "$SHA"
assert_output $'branch-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-0123456789abcdef0123456789abcdef01234567' workflow_dispatch "refs/heads/$(printf 'a%.0s' {1..60})" "$SHA"
assert_output 'branch-main-0123456789abcdef0123456789abcdef01234567' workflow_dispatch refs/heads/main "$SHA"
assert_rejected push refs/heads/feature "$SHA"
assert_rejected workflow_dispatch refs/tags/v1 "$SHA"
assert_rejected workflow_dispatch refs/heads/main not-a-sha
