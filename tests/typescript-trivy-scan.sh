#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/bin" "$tmp/service/target"
printf "lockfileVersion: '9.0'\npackages:\n  dev-tool@1.0.0:\n    resolution: {integrity: sha512-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA==}\n" > "$tmp/service/pnpm-lock.yaml"
cat > "$tmp/bin/trivy" <<'PY'
#!/usr/bin/env python3
import json, os, sys, time
args = sys.argv[1:]
if os.environ.get('TEST_TRIVY_FAIL'):
    raise SystemExit(42)
marker = os.environ.get('TEST_TRIVY_MARKER')
if marker:
    try:
        fd = os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise SystemExit(44)
    os.close(fd)
    time.sleep(0.2)
    os.unlink(marker)
if '--cache-backend' not in args or args[args.index('--cache-backend') + 1] != 'memory':
    raise SystemExit(43)
if open(args[args.index('--config') + 1]).read().strip() != '{}' or args[args.index('--ignorefile') + 1] != '/dev/null' or '--list-all-pkgs' not in args:
    raise SystemExit(45)
if 'TRIVY_SKIP_FILES' in os.environ:
    raise SystemExit(46)
findings = [{'PkgName': 'runtime', 'VulnerabilityID': 'LOW-1', 'Severity': 'LOW'}]
if '--include-dev-deps' in args:
    findings.append({'PkgName': 'dev-tool', 'VulnerabilityID': 'HIGH-1', 'Severity': 'HIGH'})
with open(args[args.index('--output') + 1], 'w', encoding='utf-8') as report:
    json.dump({'Results': [{'Target': 'pnpm-lock.yaml', 'Packages': [{'Name': 'dev-tool', 'Version': '1.0.0'}], 'Vulnerabilities': findings}]}, report)
PY
chmod +x "$tmp/bin/trivy"
export PATH="$tmp/bin:$PATH" TRIVY_DB_LOCK="$tmp/db.lock" TRIVY_SKIP_FILES=pnpm-lock.yaml
cd "$tmp/service"
"$root/scripts/typescript-trivy-scan"
PYTHONDONTWRITEBYTECODE=1 python3 - "$root" <<'PY'
import importlib.machinery, json, sys
policy = importlib.machinery.SourceFileLoader('policy', sys.argv[1] + '/scripts/typescript-policy').load_module()
report = json.load(open('target/trivy-fs.json'))
vulnerabilities = report['Results'][0]['Vulnerabilities']
assert {item['Severity'] for item in vulnerabilities} == {'LOW', 'HIGH'}
assert any(item['PkgName'] == 'dev-tool' for item in vulnerabilities)
assert not policy.security_ok(report, [], __import__('pathlib').Path('.'))
PY
set +e
TEST_TRIVY_FAIL=1 "$root/scripts/typescript-trivy-scan"
status=$?
set -e
TEST_TRIVY_MARKER="$tmp/active" "$root/scripts/typescript-trivy-scan" & first=$!
TEST_TRIVY_MARKER="$tmp/active" "$root/scripts/typescript-trivy-scan" & second=$!
wait "$first"
wait "$second"
[[ $status == 42 ]] || { echo 'scanner failure did not propagate' >&2; exit 1; }
printf 'typescript dependency scan tests passed\n'
