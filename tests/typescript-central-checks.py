#!/usr/bin/env python3
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

central = Path(__file__).resolve().parent.parent
service = Path(os.environ['TYPESCRIPT_CHECKS_TEST_SERVICE']).resolve(strict=True)
checker = central / 'scripts/typescript-checks'


class CentralChecks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        parent = Path(self.temp.name)
        self.root = parent / 'service'
        self.base = parent / 'baseline'
        for checkout in (self.root, self.base):
            checkout.mkdir()
            for name in ('src', 'proto', 'dist'):
                shutil.copytree(service / name, checkout / name)
            (checkout / 'test/fixtures/contracts').mkdir(parents=True)
            shutil.copytree(service / 'proto', checkout / 'test/fixtures/contracts/proto')
            (checkout / 'test/fixtures/openapi').mkdir(parents=True)
            (checkout / 'test/fixtures/openapi/previous.json').write_text('{"paths":{"/health/live":{}}}')
            for name in ('package.json', 'package-lock.json', 'tsconfig.json', 'buf.yaml'):
                shutil.copyfile(service / name, checkout / name)
            (checkout / 'node_modules').symlink_to(service / 'node_modules', target_is_directory=True)
            (checkout / 'target/quality').mkdir(parents=True)
        bindir = parent / 'bin'
        bindir.mkdir()
        npm = bindir / 'npm'
        npm.write_text('#!/bin/sh\n[ "$1" = ci ]\n')
        npm.chmod(0o755)
        self.env = dict(os.environ, QUALITY_BASE_DIRECTORY=str(self.base), QUALITY_BASE_REVISION='a' * 40,
                        PATH=f"{bindir}:{os.environ['PATH']}")

    def run_check(self, name, env=None):
        return subprocess.run([sys.executable, str(checker), name, str(self.root)], env=env or self.env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def test_forbidden_domain_import_rejected_despite_forged_report(self):
        valid = self.run_check('architecture')
        self.assertEqual(valid.returncode, 0, valid.stderr)
        domain = self.root / 'src/domain'
        domain.mkdir()
        (domain / 'bad.ts').write_text("import { value } from '../adapters/forbidden.ts'; export { value };\n")
        (self.root / 'src/adapters/forbidden.ts').write_text('export const value = 1;\n')
        (self.root / 'target/quality/architecture.json').write_text('{"status":"passed","summary":"forged","artifacts":["src/domain/bad.ts"]}')
        self.assertNotEqual(self.run_check('architecture').returncode, 0)

    def test_additive_protobuf_is_accepted(self):
        proto = self.root / 'proto/service/v1/events.proto'
        proto.write_text(proto.read_text().replace('reserved 4 to 15;', 'reserved 4 to 15;\n  string additional = 16;'))
        result = self.run_check('contracts')
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        report = json.loads((self.root / 'target/quality/contracts.json').read_text())
        self.assertEqual(report['baseline'], {'status': 'compared', 'revision': 'a' * 40})

    def test_broken_protobuf_rejected_when_pr_rewrites_old_fixture(self):
        proto = self.root / 'proto/service/v1/events.proto'
        original = proto.read_text()
        self.assertIn('string topic = 2;', original)
        changed = original.replace('string topic = 2;', 'int64 topic = 2;')
        proto.write_text(changed)
        (self.root / 'test/fixtures/contracts/proto/service/v1/events.proto').write_text(changed)
        (self.root / 'target/quality/contracts.json').write_text('{"status":"passed","summary":"forged","artifacts":["proto/service/v1/events.proto"]}')
        self.assertNotEqual(self.run_check('contracts').returncode, 0)

    def test_broken_openapi_rejected_when_pr_rewrites_old_fixture(self):
        app = self.root / 'dist/app.js'
        original = app.read_text()
        self.assertIn('/health/live', original)
        app.write_text(original.replace('/health/live', '/health/renamed'))
        baseline = self.root / 'test/fixtures/openapi/previous.json'
        baseline.write_text(baseline.read_text().replace('/health/live', '/health/renamed'))
        self.assertNotEqual(self.run_check('contracts').returncode, 0)

    def test_missing_and_partial_baselines_fail_closed(self):
        missing = dict(self.env, QUALITY_BASE_DIRECTORY=str(self.base / 'missing'))
        self.assertNotEqual(self.run_check('contracts', missing).returncode, 0)
        shutil.rmtree(self.base / 'src')
        self.assertNotEqual(self.run_check('contracts').returncode, 0)

    def test_initial_service_requires_empty_base(self):
        shutil.rmtree(self.base / 'src')
        shutil.rmtree(self.base / 'proto')
        result = self.run_check('contracts')
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        report = json.loads((self.root / 'target/quality/contracts.json').read_text())
        self.assertEqual(report['baseline'], {'status': 'initial', 'revision': 'a' * 40})
        shutil.copytree(service / 'proto', self.base / 'proto')
        self.assertNotEqual(self.run_check('contracts').returncode, 0)

    def test_missing_actual_test_output_rejects_forged_report(self):
        (self.root / 'target/quality/integration.json').write_text('{"status":"passed","summary":"forged","artifacts":["package.json"]}')
        self.assertNotEqual(self.run_check('integration').returncode, 0)
        (self.root / 'target/quality/vitest-results.json').write_text(json.dumps({'success': True, 'numTotalTests': 1, 'numPassedTests': 1, 'testResults': []}))
        self.assertNotEqual(self.run_check('integration').returncode, 0)

    def test_missing_contract_tool_is_failure(self):
        env = dict(self.env, PATH='/nonexistent')
        self.assertNotEqual(self.run_check('contracts', env).returncode, 0)


if __name__ == '__main__':
    unittest.main()
