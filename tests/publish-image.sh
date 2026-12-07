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
require(set(inputs) == {"language"} and inputs["language"]["default"] == "rust" and inputs["language"]["type"] == "string",
        "language is the only input and defaults to Rust")
validation = step("validate", "Validate caller event and ref")
require(validation["env"] == {
    "SOURCE_EVENT": "${{ github.event_name }}",
    "SOURCE_REF": "${{ github.ref }}",
    "SOURCE_SHA": "${{ github.sha }}",
    "SERVICE_LANGUAGE": "${{ inputs.language }}",
}, "validation derives event, ref, and SHA from caller context")
require('central/scripts/image-tags "$SOURCE_EVENT" "$SOURCE_REF" "$SOURCE_SHA" > /dev/null' in executable_lines(validation["run"]),
        "validation rejects unsupported caller context before quality")
with tempfile.TemporaryDirectory() as directory:
    os.symlink(os.path.dirname(os.path.dirname(os.path.dirname(sys.argv[1]))), os.path.join(directory, "central"))
    env = dict(os.environ, SOURCE_EVENT="push", SOURCE_REF="refs/heads/main",
               SOURCE_SHA="0123456789abcdef0123456789abcdef01234567")
    for language, allowed in (("rust", True), ("typescript", True), ("other", False), ("", False)):
        env["SERVICE_LANGUAGE"] = language
        result = subprocess.run(["bash", "-c", validation["run"]], cwd=directory, env=env, capture_output=True)
        require((result.returncode == 0) == allowed, f"language validation: {language!r}")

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
require(derive_tags["env"] == {k: v for k, v in validation["env"].items() if k != "SERVICE_LANGUAGE"}, "build derives tag identity from caller context")
require('central/scripts/image-tags "$SOURCE_EVENT" "$SOURCE_REF" "$SOURCE_SHA" > "$RUNNER_TEMP/tags.txt"' in executable_lines(derive_tags["run"]),
        "build tags come from the central tag policy")
smoke = executable_lines(step("build", "Smoke test dependency-backed readiness")["run"])
for required_line in (
    'network=$(docker network create image-smoke)',
    'postgres:17.2-alpine',
    'rabbitmq:4.1-management-alpine@sha256:0536ef62227b73fa6930a8533b96f1f957a638010a5e04f3e770ba74c646dbf9',
    'SERVICE_IDENTITY=image-smoke',
    'SERVICE_RABBITMQ_MANAGEMENT_URL=http://smoke:smoke@smoke-rabbitmq:15672',
    'dead-letter-strategy',
    'SERVICE_OTLP_ENDPOINT=http://127.0.0.1:4318',
    'SERVICE_DATABASE_URL=postgres://postgres:postgres@smoke-postgres:5432/service',
    'SERVICE_RABBITMQ_URL=amqp://smoke:smoke@smoke-rabbitmq:5672/%2f',
    'curl --fail --silent --show-error "http://127.0.0.1:$service_port/health/ready"',
):
    require(any(required_line in line for line in smoke),
            f"smoke waits for dependency-backed readiness: {required_line}")
require(not any("SERVICE_LANGUAGE" in line for line in smoke),
        "Rust and TypeScript both exercise the same RabbitMQ management and retry policy")
archive_load = 'docker load --input "$RUNNER_TEMP/image.tar"'
service_start = 'docker run --detach --name image-smoke --network "$network" --publish 127.0.0.1::8080 \\'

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
require(archive_load in smoke and service_start in smoke and smoke.index(archive_load) < smoke.index(service_start),
        "smoke loads the OCI archive before starting the service")


publish = jobs["publish"]
require(publish["needs"] == "build", "publish waits for verified build")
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

publish_lines = [
    line
    for action in publish["steps"]
    for line in executable_lines(action.get("run", ""))
]
push_lines = [line for line in publish_lines if re.search(r"\bdocker(?:\s+image)?\s+push\b", line)]
require(push_lines == ['docker push "$REGISTRY_IMAGE:$tag"'], "publish has one tag-driven push")
publish_step = executable_lines(step("publish", "Publish verified image")["run"])
require("while IFS= read -r tag; do" in publish_step, "publish iterates build-generated tags")
tag_file_lines = [line for line in publish_lines if "tags.txt" in line]
require(tag_file_lines == ["done < image-transfer/tags.txt"],
        "publish reads only the generated tag file and never overwrites it")
require('digest=$(docker buildx imagetools inspect --format \'{{.Manifest.Digest}}\' "$REGISTRY_IMAGE:sha-$SOURCE_SHA")' in publish_step,
        "publish queries the registry manifest digest")
require("[[ $digest =~ ^sha256:[0-9a-f]{64}$ ]]" in publish_step, "registry digest is validated")
require("printf 'digest=%s\\n' \"$digest\" >> \"$GITHUB_OUTPUT\"" in publish_step,
        "publish exports the queried digest")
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
