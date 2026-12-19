#!/usr/bin/env python3
import importlib.machinery
import importlib.util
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
loader = importlib.machinery.SourceFileLoader('policy', str(central / 'scripts/typescript-policy'))
spec = importlib.util.spec_from_loader(loader.name, loader)
policy = importlib.util.module_from_spec(spec)
loader.exec_module(policy)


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
            for name in ('package.json', 'pnpm-lock.yaml', 'tsconfig.json', 'buf.yaml'):
                shutil.copyfile(service / name, checkout / name)
            (checkout / 'node_modules').symlink_to(service / 'node_modules', target_is_directory=True)
            (checkout / 'target/quality').mkdir(parents=True)
        bindir = parent / 'bin'
        bindir.mkdir()
        pnpm = bindir / 'pnpm'
        pnpm.write_text('#!/bin/sh\nif [ "$1" = --version ]; then echo 12.27.0; else [ "$1" = install ]; fi\n')
        pnpm.chmod(0o755)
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

    def assert_external_infrastructure_rejected(self):
        for layer in ('domain', 'application'):
            source = self.root / 'src' / layer / 'forbidden-import.ts'
            source.parent.mkdir(parents=True, exist_ok=True)
            for package in ('fastify', 'pg', 'amqplib', '@opentelemetry/api'):
                with self.subTest(layer=layer, package=package):
                    source.write_text(f"import '{package}';\n")
                    result = self.run_check('architecture')
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertIn('forbidden architecture dependency', result.stderr)
            source.unlink()
    def test_symlinked_node_modules_rejects_external_infrastructure(self):
        valid = self.run_check('architecture')
        self.assertEqual(valid.returncode, 0, valid.stderr)
        self.assert_external_infrastructure_rejected()

    def test_package_symlinks_reject_external_infrastructure(self):
        modules = self.root / 'node_modules'
        modules.unlink()
        modules.mkdir()
        for path in (service / 'node_modules').iterdir():
            (modules / path.name).symlink_to(path, target_is_directory=path.is_dir())
        valid = self.run_check('architecture')
        self.assertEqual(valid.returncode, 0, valid.stderr)
        self.assert_external_infrastructure_rejected()
        (modules / 'transport-alias').symlink_to(service / 'node_modules/fastify', target_is_directory=True)
        for layer in ('domain', 'application'):
            source = self.root / 'src' / layer / 'aliased.ts'
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_text("import 'transport-alias';\n")
            result = self.run_check('architecture')
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn('forbidden architecture dependency', result.stderr)
            source.unlink()


    def test_type_only_chained_and_unresolved_infrastructure_rejected(self):
        valid = self.run_check('architecture')
        self.assertEqual(valid.returncode, 0, valid.stderr)
        cases = {
            'domain/typed.ts': "import type { Pool } from 'pg';\nexport type Connection = Pool;\n",
            'application/typed-adapter.ts': "import type { Config } from '../config.ts';\nexport type Settings = Config;\n",
            'domain/chained.ts': "import { startTelemetry } from '../telemetry.ts';\nexport const started = startTelemetry;\n",
            'application/migrate.ts': "import 'node-pg-migrate';\n",
            'application/swagger.ts': "import '@fastify/swagger';\n",
        }
        for name, text in cases.items():
            with self.subTest(name=name):
                source = self.root / 'src' / name
                source.parent.mkdir(parents=True, exist_ok=True)
                source.write_text(text)
                result = self.run_check('architecture')
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn('forbidden architecture dependency', result.stderr)
                self.assertIn(f'src/{name}', result.stderr)
                source.unlink()

    def test_type_only_cycle_accepted_and_runtime_cycle_rejected(self):
        application = self.root / 'src/application'
        application.mkdir(parents=True, exist_ok=True)
        (application / 'cycle-a.ts').write_text("import type { B } from './cycle-b.ts';\nexport interface A { b?: B }\n")
        (application / 'cycle-b.ts').write_text("import type { A } from './cycle-a.ts';\nexport interface B { a?: A }\nexport const b = 1;\n")
        accepted = self.run_check('architecture')
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        (application / 'cycle-b.ts').write_text("import { a } from './cycle-a.ts';\nexport const b = () => a;\n")
        (application / 'cycle-a.ts').write_text("import { b } from './cycle-b.ts';\nexport const a = () => b;\n")
        rejected = self.run_check('architecture')
        self.assertNotEqual(rejected.returncode, 0, rejected.stdout)
        self.assertIn('no-circular-dependencies', rejected.stderr)
        for name in ('cycle-a.ts', 'cycle-b.ts'): (application / name).unlink()
        # A runtime cycle that the analyzer reports only through shorter cycles with type-only edges.
        hidden = {'a': ('b', 'c'), 'b': ('c', 'a'), 'c': ('a', 'b')}
        for name, (runtime, typed) in hidden.items():
            (application / f'hidden-{name}.ts').write_text(
                f"import {{ {runtime} }} from './hidden-{runtime}.ts';\nimport type {{ {typed.upper()} }} from './hidden-{typed}.ts';\n"
                f"export interface {name.upper()} {{ tag?: string }}\nexport const {name} = () => 1;\n")
        hidden_result = self.run_check('architecture')
        self.assertNotEqual(hidden_result.returncode, 0, hidden_result.stdout)
        self.assertIn('src/application/hidden-a.ts (no-circular-dependencies)', hidden_result.stderr)

    def test_domain_and_application_reject_jsx_and_tsx_entrypoints(self):
        for extension in ('tsx', 'jsx'):
            entry = self.root / 'src' / f'config.{extension}'
            entry.write_text('export const forbidden = 1;\n')
            for layer in ('domain', 'application'):
                source = self.root / 'src' / layer / 'forbidden-entry.ts'
                source.parent.mkdir(parents=True, exist_ok=True)
                source.write_text(f"import {{ forbidden }} from '../config.{extension}'; export {{ forbidden }};\n")
                result = self.run_check('architecture')
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn('forbidden architecture dependency', result.stderr)
                source.unlink()
            entry.unlink()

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

    def test_integration_pass_runs_only_container_tests_outside_unit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'node_modules').symlink_to(service / 'node_modules', target_is_directory=True)
            shutil.copyfile(service / 'package.json', root / 'package.json')
            (root / 'test/unit').mkdir(parents=True)
            fast = root / 'test/unit/fast.test.mjs'
            fast.write_text('import { test } from "vitest";\n')
            container = root / 'test/postgres.test.mjs'
            container.write_text('import { test } from "vitest";\nimport { PostgreSqlContainer } from "@testcontainers/postgresql";\n')
            def report(*paths, status='passed'):
                return {'testResults': [{'name': str(p), 'assertionResults': [{'status': status}]} for p in paths]}
            self.assertIsNone(policy.test_partition(root, report(fast), report(container)))
            # The unit tests ran in the integration pass too (a test.dir the gate did not override).
            self.assertIn('test/unit/', policy.test_partition(root, report(fast), report(container, fast)))
            # The unit pass missed a test in test/unit/, or never ran.
            self.assertIn('unit pass', policy.test_partition(root, None, report(container)))
            self.assertIn('unit pass', policy.test_partition(root, report(fast, container), report(container)))
            # Fast tests moved outside test/unit/ are not integration evidence.
            moved = root / 'test/fast/fake.test.mjs'
            moved.parent.mkdir()
            moved.write_text('import { test } from "vitest";\n// import { GenericContainer } from "testcontainers";\n/* import "testcontainers"; */\n')
            self.assertIn('Testcontainers', policy.test_partition(root, report(fast), report(container, moved)))
            for text in ('const fake = true; // import("testcontainers")\n',
                         'const s = \'import("testcontainers")\';\n',
                         'const src = `\nimport { GenericContainer } from "testcontainers";\n`;\n',
                         'loader.import("testcontainers"); $import("testcontainers");\n',
                         'const pattern = /import("testcontainers")/;\n'):
                moved.write_text(text)
                self.assertIn('Testcontainers', policy.test_partition(root, report(fast), report(container, moved)), text)
            moved = moved.rename(moved.with_suffix('.ts'))
            for text in ('import type { StartedTestContainer } from "testcontainers";\n',
                         'import { type StartedTestContainer } from "testcontainers";\n',
                         'type C = import("testcontainers").GenericContainer;\n'):
                moved.write_text(text)
                self.assertIn('Testcontainers', policy.test_partition(root, report(fast), report(container, moved)), text)
            moved.write_text('import{GenericContainer}from"testcontainers";\n')
            self.assertIsNone(policy.test_partition(root, report(fast), report(container, moved)))
            moved.write_text('const { GenericContainer } = await import("testcontainers");\n')
            self.assertIsNone(policy.test_partition(root, report(fast), report(container, moved)))
            # A unit test with a name the gate's pattern does not know still has to run in the unit pass.
            odd = root / 'test/unit/odd.check.ts'
            odd.write_text('')
            self.assertIn('did not run', policy.test_partition(root, None, report(container)))
            self.assertIsNone(policy.test_partition(root, report(fast, odd), report(container, moved)))
            odd.unlink()
            self.assertIn('no passing', policy.test_partition(root, report(fast), report(container, status='failed')))
            self.assertIn('invalid', policy.test_partition(root, report(fast), {}))
            fast.unlink()
            self.assertIsNone(policy.test_partition(root, None, report(container)))
            (root / 'test/unit/.gitkeep').write_text('')
            self.assertIn('did not run', policy.test_partition(root, None, report(container)))
            self.assertIsNone(policy.test_partition(root, report(), report(container)))
            self.assertIn('unit pass', policy.test_partition(root, report(container), report(container)))

    def test_missing_contract_tool_is_failure(self):
        env = dict(self.env, PATH='/nonexistent')
        self.assertNotEqual(self.run_check('contracts', env).returncode, 0)


if __name__ == '__main__':
    unittest.main()
