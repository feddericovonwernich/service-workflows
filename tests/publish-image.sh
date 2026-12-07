#!/usr/bin/env bash
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
WORKFLOW=${WORKFLOW:-"$ROOT/.github/workflows/publish-image.yml"}
TAGS="$ROOT/scripts/image-tags"
SHA=0123456789abcdef0123456789abcdef01234567

main_tags=$("$TAGS" push refs/heads/main "$SHA")
dispatch_tags=$("$TAGS" workflow_dispatch refs/heads/release "$SHA")
[[ $main_tags == $'main\nsha-'* ]] || exit 1
[[ $dispatch_tags != *main* ]] || exit 1
if "$TAGS" pull_request refs/pull/1/merge "$SHA" >/dev/null 2>&1; then
  printf '%s\n' 'pull request event must be rejected before quality' >&2
  exit 1
fi

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/bin" "$tmp/scripts"
cp "$ROOT/scripts/publish-candidate" "$tmp/scripts/"
cat > "$tmp/scripts/image-smoke" <<'SH'
#!/usr/bin/env bash
echo "smoke $1" >> "$LOG"
[[ ${FAIL_SMOKE:-0} == 0 ]]
SH
cat > "$tmp/bin/docker" <<'SH'
#!/usr/bin/env bash
echo "$*" >> "$LOG"
if [[ ${BROKER_FAILED:-0} == 1 ]]; then
  if [[ $1 == exec && $2 == --user && $3 == rabbitmq && $4 == smoke-rabbitmq ]]; then exit 1; fi
  if [[ $1 == inspect ]]; then echo false; fi
fi
if [[ $1 == buildx && $2 == imagetools && $3 == inspect ]]; then
  printf 'sha256:%064d\n' 1
fi
SH
chmod +x "$tmp/scripts/"* "$tmp/bin/docker"
printf 'main\nsha-%s\n' "$SHA" > "$tmp/tags"
for failure in 0 1; do
  : > "$tmp/log"
  : > "$tmp/output"
  if PATH="$tmp/bin:$PATH" LOG="$tmp/log" FAIL_SMOKE="$failure" \
      GITHUB_RUN_ID=42 GITHUB_RUN_ATTEMPT=1 GITHUB_OUTPUT="$tmp/output" \
      "$tmp/scripts/publish-candidate" ghcr.io/example/service "$SHA" "$tmp/tags"; then
    [[ $failure == 0 ]]
    [[ $(grep -c '^buildx imagetools create ' "$tmp/log") == 2 ]]
    grep -Fq 'digest=sha256:' "$tmp/output"
  else
    [[ $failure == 1 ]]
    if grep -q '^buildx imagetools create ' "$tmp/log"; then
      echo 'failed health check promoted a release tag' >&2
      exit 1
    fi
    [[ ! -s $tmp/output ]]
  fi
done
: > "$tmp/log"
if PATH="$tmp/bin:$PATH" LOG="$tmp/log" BROKER_FAILED=1 \
    "$ROOT/scripts/image-smoke" local/service:build >/dev/null 2>&1; then
  echo 'stopped broker must fail the image smoke test' >&2
  exit 1
fi
grep -Fxq 'logs smoke-rabbitmq' "$tmp/log"


python3 - "$WORKFLOW" <<'PY'
import hashlib
import io
import os
import re
import subprocess
import sys
import tarfile
from pathlib import Path
import tempfile
import yaml

with open(sys.argv[1], encoding="utf-8") as workflow_file:
    workflow = yaml.load(workflow_file, Loader=yaml.BaseLoader)

jobs = workflow["jobs"]

def step(job, name):
    return next(s for s in jobs[job]["steps"] if s.get("name") == name)

def executable_lines(script):
    return [
        line.strip()
        for line in script.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]

def require(condition, message):
    if not condition:
        raise SystemExit(f"publisher workflow contract failed: {message}")

inputs = workflow["on"]["workflow_call"]["inputs"]
require(set(inputs) == {"language", "application-path"} and inputs["language"]["default"] == "rust"
        and inputs["application-path"]["default"] == ".",
        "language and application directory have backwards-compatible defaults")
validation = step("validate", "Validate caller event and ref")
require(validation["env"] == {
    "SOURCE_EVENT": "${{ github.event_name }}",
    "SOURCE_REF": "${{ github.ref }}",
    "SOURCE_SHA": "${{ github.sha }}",
    "SERVICE_LANGUAGE": "${{ inputs.language }}",
    "APPLICATION_PATH": "${{ inputs.application-path }}",
}, "validation derives event, ref, and SHA from caller context")
require('central/scripts/image-tags "$SOURCE_EVENT" "$SOURCE_REF" "$SOURCE_SHA" > /dev/null' in executable_lines(validation["run"]),
        "validation rejects unsupported caller context before quality")
with tempfile.TemporaryDirectory() as directory:
    os.symlink(os.path.dirname(os.path.dirname(os.path.dirname(sys.argv[1]))), os.path.join(directory, "central"))
    env = dict(os.environ, SOURCE_EVENT="push", SOURCE_REF="refs/heads/main",
               SOURCE_SHA="0123456789abcdef0123456789abcdef01234567")
    for language, path, allowed in (("rust", ".", True), ("typescript", ".", True),
                                    ("typescript", "template", True), ("rust", "template", False),
                                    ("typescript", "../service", False), ("other", ".", False)):
        env["SERVICE_LANGUAGE"] = language
        env["APPLICATION_PATH"] = path
        result = subprocess.run(["bash", "-c", validation["run"]], cwd=directory, env=env, capture_output=True)
        require((result.returncode == 0) == allowed, f"language/directory validation: {language!r}/{path!r}")

quality = jobs["quality"]
ts_quality = jobs["quality_typescript"]
require(quality["needs"] == ts_quality["needs"] == "validate", "quality waits for caller-context validation")
require(quality["uses"] == "./.github/workflows/quality.yml", "Rust uses the reusable quality gate")
require(ts_quality["uses"] == "./.github/workflows/typescript-quality.yml", "TypeScript uses the reusable quality gate")
require(quality["if"] == "${{ inputs.language == 'rust' }}" and ts_quality["if"] == "${{ inputs.language == 'typescript' }}",
        "quality jobs are mutually exclusive")
require(quality["permissions"] == ts_quality["permissions"] == {"contents": "read", "pull-requests": "read"},
        "nested quality jobs use read-only permissions required by their workflows")
build = jobs["build"]
require(set(build["needs"]) == {"validate", "quality", "quality_typescript"}, "build waits for both selected and skipped quality jobs")
require(build["if"] == "${{ !cancelled() && needs.validate.result == 'success' && ((inputs.language == 'rust' && needs.quality.result == 'success' && needs.quality_typescript.result == 'skipped') || (inputs.language == 'typescript' && needs.quality_typescript.result == 'success' && needs.quality.result == 'skipped')) }}",
        "only the selected successful quality gate permits build")
checkout = step("build", "Check out caller service")
require(checkout["with"]["ref"] == "${{ github.sha }}", "caller service checkout uses exact caller SHA")
derive_tags = step("build", "Derive allowed tags")
require(derive_tags["env"] == {k: v for k, v in validation["env"].items() if k not in ("SERVICE_LANGUAGE", "APPLICATION_PATH")}, "build derives tag identity from caller context")
require('central/scripts/image-tags "$SOURCE_EVENT" "$SOURCE_REF" "$SOURCE_SHA" > "$RUNNER_TEMP/tags.txt"' in executable_lines(derive_tags["run"]),
        "build tags come from the central tag policy")
smoke = executable_lines(step("build", "Smoke test dependency-backed readiness")["run"])
require('docker load --input "$RUNNER_TEMP/image.tar"' in smoke and
        'central/scripts/image-smoke local/service:build' in smoke,
        "build smoke tests the loaded image with the shared dependency-backed smoke test")
smoke_script = (Path(sys.argv[1]).resolve().parents[2] / "scripts/image-smoke").read_text()
for required in ("postgres:17.2-alpine", "rabbitmq:4.1-management-alpine",
                 "SERVICE_IDENTITY=image-smoke", "SERVICE_RABBITMQ_MANAGEMENT_URL",
                 "dead-letter-strategy", "/health/ready"):
    require(required in smoke_script, f"dependency-backed smoke includes {required}")

with tempfile.TemporaryDirectory() as directory:
    base = Path(directory)
    fixtures = base / "fixtures"
    bins = base / "bin"
    fixtures.mkdir()
    bins.mkdir()
    for tool, archive, checksum in (
        ("trivy", "trivy_0.76.2_Linux-64bit.tar.gz", "trivy_0.76.2_checksums.txt"),
        ("syft", "syft_1.57.2_linux_amd64.tar.gz", "syft_1.57.2_checksums.txt"),
    ):
        payload = b"fixture binary\n"
        with tarfile.open(fixtures / archive, "w:gz") as bundle:
            member = tarfile.TarInfo(tool)
            member.size = len(payload)
            member.mode = 0o755
            bundle.addfile(member, io.BytesIO(payload))
        digest = hashlib.sha256((fixtures / archive).read_bytes()).hexdigest()
        (fixtures / checksum).write_text(f"{digest}  {archive}\n")
    curl = bins / "curl"
    curl.write_text("""#!/usr/bin/env python3
import os, pathlib, sys
args = sys.argv[1:]
output = pathlib.Path(args[args.index('--output') + 1])
url = args[-1]
payload = (pathlib.Path(os.environ['FIXTURES']) / url.rsplit('/', 1)[-1]).read_bytes()
if output.name == os.environ.get('CORRUPT'):
    payload += b'corrupt'
output.write_bytes(payload)
""")
    curl.chmod(0o755)
    install_tools = step("build", "Install pinned image security tools")["run"]
    for corrupt in ("", "trivy.tar.gz", "syft.tar.gz"):
        work = base / ("work-" + (corrupt or "valid"))
        work.mkdir()
        runner = work / "runner"
        runner.mkdir()
        env = dict(os.environ, PATH=f"{bins}:{os.environ['PATH']}", FIXTURES=str(fixtures),
                   RUNNER_TEMP=str(runner), CORRUPT=corrupt)
        result = subprocess.run(["bash", "-c", install_tools], cwd=work, env=env, capture_output=True)
        require((result.returncode == 0) == (corrupt == ""), f"tool checksum verification: {corrupt or 'valid'}")
require(smoke.index('docker load --input "$RUNNER_TEMP/image.tar"') <
        smoke.index('central/scripts/image-smoke local/service:build'), "archive loaded before smoke")
with tempfile.TemporaryDirectory() as directory:
    source = Path(directory) / "build-runner"
    target = Path(directory) / "publish-runner"
    source.mkdir()
    target.mkdir()
    (source / "image.tar").write_bytes(b"verified image")
    scan = executable_lines(step("build", "Scan image and generate SBOM")["run"])
    checksum_command = next(line for line in scan if "image.tar.sha256" in line)
    subprocess.run(["bash", "-c", checksum_command], check=True, env=dict(os.environ, RUNNER_TEMP=str(source)))
    for name in ("image.tar", "image.tar.sha256"):
        (source / name).rename(target / name)
    source.rmdir()
    require(subprocess.run(["sha256sum", "--check", "image.tar.sha256"], cwd=target,
                           capture_output=True).returncode == 0,
            "image checksum verifies after transfer to a different runner")
    (target / "image.tar").write_bytes(b"tampered image")
    require(subprocess.run(["sha256sum", "--check", "image.tar.sha256"], cwd=target,
                           capture_output=True).returncode != 0,
            "transferred image corruption is rejected")



publish = jobs["publish"]
require(publish["needs"] == "build", "publish waits for verified build")
require(publish["if"] == "${{ !cancelled() && needs.build.result == 'success' }}",
        "publish runs after a successful build even when the other language quality job is skipped")
def packages_write(permissions):
    return permissions == "write-all" or (
        isinstance(permissions, dict) and permissions.get("packages") == "write"
    )

write_jobs = set()
for name, job in jobs.items():
    permissions = job.get("permissions", workflow.get("permissions", {}))
    if packages_write(permissions):
        write_jobs.add(name)
require(write_jobs == {"publish"}, "only publish has effective package-write permission")

publish_step = step("publish", "Publish verified image")["run"]
require('central/scripts/publish-candidate' in publish_step and
        'image-transfer/tags.txt' in publish_step, "publish verifies candidate before tag promotion")
evidence_step = step("publish", "Add published image evidence")
require(evidence_step["env"] == {
    "REGISTRY_DIGEST": "${{ steps.registry.outputs.digest }}",
    "SERVICE_LANGUAGE": "${{ inputs.language }}"
}, "evidence consumes the registry-step digest and selected language")
evidence = executable_lines(evidence_step["run"])
require(any(line.startswith('jq --arg digest "$REGISTRY_DIGEST"') for line in evidence) and
        any("digest: $digest" in line and "sbom_reference" in line for line in evidence),
        "evidence records the queried GHCR digest")
require('check-jsonschema --schemafile "$schema" quality/quality-evidence.json' in evidence and
        'schema=central/schemas/quality-evidence.schema.json' in evidence and
        'schema=central/schemas/typescript-evidence.schema.json' in evidence,
        "published evidence is schema-validated for the selected language")

print("publish-image workflow contracts passed")
PY

printf '%s\n' 'publish-image tests passed'
