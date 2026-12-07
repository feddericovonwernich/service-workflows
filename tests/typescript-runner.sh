#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/bin" "$tmp/template fixture" "$tmp/cache" "$tmp/central/scripts"
cp "$root/scripts/run-typescript-quality" "$tmp/central/scripts/"
root="$tmp/central"
cat > "$tmp/template fixture/generate.mjs" <<'JS'
import { mkdirSync, writeFileSync } from 'node:fs';
const [name, owner, destination] = process.argv.slice(2);
mkdirSync(destination);
writeFileSync(`${destination}/package.json`, JSON.stringify({ name, owner }));
JS
mkdir -p "$tmp/template fixture/template/proto"
printf 'trusted baseline\n' > "$tmp/template fixture/template/proto/old.proto"
git -C "$tmp/template fixture" init -q
git -C "$tmp/template fixture" add generate.mjs template/proto/old.proto
git -C "$tmp/template fixture" -c user.name=fixture -c user.email=fixture@example.invalid commit -qm initial
cat > "$tmp/bin/docker" <<'DOCKER'
#!/usr/bin/env bash
set -euo pipefail
if [[ $1 == pull ]]; then [[ $2 == "$TEST_IMAGE" ]]; exit; fi
printf '%s\n' "$@" > "$DOCKER_ARGS"
for argument in "$@"; do
  if [[ $argument == *:/etc/passwd:ro ]]; then
    identity_path=${argument%:/etc/passwd:ro}
    printf '%s\n' "$identity_path" > "$IDENTITY_PATH"
    cp "$identity_path" "$IDENTITY_CAPTURE"
  elif [[ $argument == QUALITY_BASE_DIRECTORY=* ]]; then
    baseline=${argument#QUALITY_BASE_DIRECTORY=}
    printf '%s\n' "$baseline" > "$BASE_PATH"
    if [[ -f $baseline/template/proto/old.proto ]]; then cp "$baseline/template/proto/old.proto" "$BASE_CAPTURE"; fi
    if [[ -f $baseline/proto/old.proto ]]; then cp "$baseline/proto/old.proto" "$BASE_CAPTURE"; fi
  fi
done
if [[ ${DOCKER_STATUS:-0} != 0 ]]; then exit "$DOCKER_STATUS"; fi
if [[ ${MOCK_GATE:-0} == 1 ]]; then exit 0; fi
while [[ $# -gt 0 && $1 != "$TEST_IMAGE" ]]; do
  if [[ $1 == --workdir ]]; then cd "$2"; fi
  shift
done
[[ $# -gt 0 ]]
shift
exec "$@"
DOCKER
chmod +x "$tmp/bin/docker"
python3 - "$tmp/docker.sock" <<'PY'
import socket, sys
sock = socket.socket(socket.AF_UNIX)
sock.bind(sys.argv[1])
sock.close()
PY
export PATH="$tmp/bin:$PATH" DOCKER_HOST="unix://$tmp/docker.sock" XDG_CACHE_HOME="$tmp/cache"
QUALITY_SOURCE_REVISION="$(git -C "$tmp/template fixture" rev-parse HEAD)"
export QUALITY_SOURCE_REVISION DOCKER_ARGS="$tmp/docker-args"
export IDENTITY_PATH="$tmp/identity-path" IDENTITY_CAPTURE="$tmp/identity-capture" BASE_PATH="$tmp/base-path" BASE_CAPTURE="$tmp/base-capture"
TEST_IMAGE="ghcr.io/example/quality-tools@sha256:$(printf 'a%.0s' {1..64})"
export TEST_IMAGE
if "$root/scripts/run-typescript-quality" --generate "$tmp/template fixture" "$tmp/missing-pin" example-owner >/dev/null 2>&1; then
  echo 'missing image pin accepted' >&2; exit 1
fi
[[ ! -e $DOCKER_ARGS ]]
printf '%s\n' 'ghcr.io/example/quality-tools:latest' > "$root/scripts/typescript-quality-tools-image"
if "$root/scripts/run-typescript-quality" --generate "$tmp/template fixture" "$tmp/invalid-pin" example-owner >/dev/null 2>&1; then
  echo 'invalid image pin accepted' >&2; exit 1
fi
[[ ! -e $DOCKER_ARGS ]]
printf '%s\n' "$TEST_IMAGE" > "$root/scripts/typescript-quality-tools-image"
destination="$tmp/generated services/quality-check"
"$root/scripts/run-typescript-quality" --generate "$tmp/template fixture" "$destination" example-owner
node -e 'const p = require(process.argv[1]); if (p.name !== "quality-check" || p.owner !== "example-owner") process.exit(1)' "$destination/package.json"
grep -Fxq "$tmp/generated services:$tmp/generated services" "$DOCKER_ARGS"
[[ -s $IDENTITY_CAPTURE && ! -e $(<"$IDENTITY_PATH") ]]
awk -F: -v uid="$(id -u)" -v gid="$(id -g)" '$3 == uid && $4 == gid { found = 1 } END { exit !found }' "$IDENTITY_CAPTURE"
if DOCKER_STATUS=42 "$root/scripts/run-typescript-quality" --generate "$tmp/template fixture" "$tmp/failure" example-owner >/dev/null 2>&1; then
  echo 'failed container was accepted' >&2; exit 1
fi
[[ ! -e $(<"$IDENTITY_PATH") ]]
if grep -Fq "$tmp/docker.sock:$tmp/docker.sock" "$DOCKER_ARGS"; then echo 'generator received Docker socket' >&2; exit 1; fi
if "$root/scripts/run-typescript-quality" --generate "$tmp/template fixture" "$tmp/bad" 'bad/owner' >/dev/null 2>&1; then
  echo 'invalid owner accepted' >&2; exit 1
fi
printf 'untrusted working-tree rewrite\n' > "$tmp/template fixture/template/proto/old.proto"
MOCK_GATE=1 "$root/scripts/run-typescript-quality" "$tmp/template fixture" "$tmp/evidence/quality.json"
[[ $(<"$BASE_CAPTURE") == 'trusted baseline' && ! -e $(<"$BASE_PATH") ]]
grep -Fxq "QUALITY_BASE_REVISION=$QUALITY_SOURCE_REVISION" "$DOCKER_ARGS"
rm "$BASE_CAPTURE"
QUALITY_BASE_KIND=template MOCK_GATE=1 "$root/scripts/run-typescript-quality" "$tmp/template fixture" "$tmp/evidence/template.json"
[[ $(<"$BASE_CAPTURE") == 'trusted baseline' && ! -e $(<"$BASE_PATH") ]]
if QUALITY_BASE_REVISION=ffffffffffffffffffffffffffffffffffffffff MOCK_GATE=1 "$root/scripts/run-typescript-quality" "$tmp/template fixture" "$tmp/evidence/missing.json" >/dev/null 2>&1; then
  echo 'unavailable baseline accepted' >&2; exit 1
fi
rm "$BASE_CAPTURE"
git -C "$tmp/template fixture" worktree add -q -b linked-fixture "$tmp/linked service"
MOCK_GATE=1 "$root/scripts/run-typescript-quality" "$tmp/linked service" "$tmp/evidence/linked.json"
[[ $(<"$BASE_CAPTURE") == 'trusted baseline' ]]
mkdir -p "$tmp/initial service"
git -C "$tmp/initial service" init -q
QUALITY_SOURCE_REVISION=none MOCK_GATE=1 "$root/scripts/run-typescript-quality" "$tmp/initial service" "$tmp/evidence/initial.json"
grep -Fxq 'QUALITY_BASE_REVISION=none' "$DOCKER_ARGS"
grep -Fxq 'TRIVY_CACHE_DIR=/tmp/trivy-cache' "$DOCKER_ARGS"
grep -Fxq 'TRIVY_DB_LOCK=/tmp/trivy-db-lock' "$DOCKER_ARGS"
grep -Fxq "$tmp/cache/typescript-service-quality/trivy/db:/tmp/trivy-cache/db" "$DOCKER_ARGS"
grep -Fxq "$tmp/cache/typescript-service-quality/trivy/lock:/tmp/trivy-db-lock" "$DOCKER_ARGS"
grep -Fxq 'QUALITY_PNPM_STORE=/pnpm-store' "$DOCKER_ARGS"
grep -Fxq 'QUALITY_ARTIFACT_CACHE=/verified-artifacts' "$DOCKER_ARGS"
grep -Fxq "$tmp/cache/typescript-service-quality/pnpm-store:/pnpm-store" "$DOCKER_ARGS"
grep -Fxq "$tmp/cache/typescript-service-quality/verified-artifacts:/verified-artifacts" "$DOCKER_ARGS"
ephemeral=$(grep -F ':/tmp/trivy-cache' "$DOCKER_ARGS" | grep -v ':/tmp/trivy-cache/db')
[[ -n $ephemeral && ! -e ${ephemeral%:/tmp/trivy-cache} ]]
MOCK_GATE=1 "$root/scripts/run-typescript-quality" --mutation "$tmp/template fixture" "$tmp/evidence/mutation.json"
if grep -Fq 'TRIVY_CACHE_DIR=' "$DOCKER_ARGS"; then echo 'mutation unexpectedly received Trivy cache' >&2; exit 1; fi
printf 'typescript runner generation tests passed\n'
