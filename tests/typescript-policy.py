import importlib.machinery
from contextlib import redirect_stdout
import base64
import gzip
import hashlib
import io
import os
import tarfile
import importlib.util
import unittest
import json
import tempfile
import subprocess
import sys
from unittest.mock import patch
from pathlib import Path

loader = importlib.machinery.SourceFileLoader('policy', 'scripts/typescript-policy')
spec = importlib.util.spec_from_loader(loader.name, loader)
policy = importlib.util.module_from_spec(spec)
loader.exec_module(policy)

class RunnerTests(unittest.TestCase):
    def test_output_is_streamed_logged_and_failure_propagates(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / 'run.log'
            code = (
                "import importlib.machinery, pathlib, sys; "
                "p=importlib.machinery.SourceFileLoader('p','scripts/typescript-policy').load_module(); "
                "f=open(sys.argv[1],'wb'); "
                "p.run_named('licenses',[sys.executable,'-u','-c',"
                "\"import sys,time; print('visible',flush=True); time.sleep(0.5); sys.exit(7)\"],pathlib.Path('.'),f)"
            )
            with subprocess.Popen([sys.executable, '-u', '-c', code, str(log)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as process:
                self.assertEqual(process.stdout.readline(), b'[typescript-quality] licenses\n')
                self.assertEqual(process.stdout.readline(), b'visible\n')
                self.assertIsNone(process.poll())
                process.communicate(timeout=5)
                self.assertNotEqual(process.returncode, 0)
            self.assertEqual(log.read_bytes(), b'visible\n')

    def test_npm_ignore_scripts_does_not_run_install_hooks(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            package = {'name': 'fixture', 'version': '1.0.0', 'scripts': {'postinstall': "node -e \"require('fs').writeFileSync('hook-ran','yes')\""}}
            (root / 'package.json').write_text(json.dumps(package))
            (root / 'package-lock.json').write_text(json.dumps({'name': 'fixture', 'version': '1.0.0', 'lockfileVersion': 3, 'requires': True, 'packages': {'': {'name': 'fixture', 'version': '1.0.0', 'hasInstallScript': True}}}))
            subprocess.run(['npm', 'ci', '--ignore-scripts', '--no-audit', '--no-fund'], cwd=root, check=True, stdout=subprocess.DEVNULL)
            self.assertFalse((root / 'hook-ran').exists())

class PolicyTests(unittest.TestCase):
    def test_coverage_is_not_rounded(self):
        self.assertFalse(policy.coverage_ok(80, 100))
        self.assertTrue(policy.coverage_ok(81, 100))
        self.assertFalse(policy.coverage_ok(0, 0))
        self.assertFalse(policy.coverage_ok(101, 100))

    def test_production_coverage_excludes_tests_and_reconciles_totals(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            src = root / 'src'
            src.mkdir()
            source = src / 'app.ts'
            source.touch()
            lines = {'covered': 81, 'total': 100}
            report = {'total': {'lines': lines}, str(source): {'lines': lines}}
            self.assertTrue(policy.production_coverage(report, root))
            self.assertFalse(policy.production_coverage({'total': {'lines': lines}}, root))
            source.write_text("import './tests/hidden.js'; export const value = 1;")
            hidden = src / 'tests/hidden.ts'
            hidden.parent.mkdir()
            hidden.write_text('export const dangerous = () => 1;')
            self.assertFalse(policy.production_coverage(report, root))
            with self.assertRaises(ValueError): policy.production_sources(root)
            hidden.unlink()
            hidden.parent.rmdir()
            test = src / 'app.test.ts'
            test.touch()
            self.assertFalse(policy.production_coverage(report, root))
            test.unlink()
            self.assertFalse(policy.production_coverage({'total': {'lines': lines}, str(source): {'lines': {'covered': 82, 'total': 100}}}, root))
            (src / 'missing.ts').touch()
            self.assertFalse(policy.production_coverage(report, root))
            (src / 'missing.ts').unlink()
            declaration_lookalike = src / 'auth.d.js'
            declaration_lookalike.write_text('export const authenticate = () => false;')
            source.write_text("import './auth.d.js';")
            self.assertFalse(policy.production_coverage(report, root))
            declaration_lookalike.unlink()
            other_generated = src / 'generated'
            other_generated.mkdir()
            (other_generated / 'extra.ts').write_text('export const extra = 1;')
            self.assertFalse(policy.production_coverage(report, root))
            (other_generated / 'extra.ts').unlink()
            other_generated.rmdir()
            (src / 'linked').symlink_to(root, target_is_directory=True)
            self.assertFalse(policy.production_coverage(report, root))

    def test_generated_exclusion_requires_exact_regenerated_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            src = root / 'src'
            generated = src / 'contracts/generated'
            generated.mkdir(parents=True)
            (src / 'app.ts').write_text("import './contracts/generated/schema.js';")
            (generated / 'schema.ts').write_text('generated output')
            plugin = root / 'node_modules/@bufbuild/protoc-gen-es'
            plugin.mkdir(parents=True)
            (plugin / 'package.json').write_text(json.dumps({'name': '@bufbuild/protoc-gen-es', 'version': '2.11.0'}))
            def generate(args, **kwargs):
                output = Path(args[args.index('--output') + 1]) / 'generated'
                output.mkdir()
                (output / 'schema.ts').write_text('generated output')
            with patch.object(policy.subprocess, 'run', side_effect=generate):
                self.assertEqual(policy.production_sources(root), {(src / 'app.ts').resolve()})
                (generated / 'hidden.ts').write_text('export const payload = 1;')
                with self.assertRaises(ValueError): policy.production_sources(root)

    def test_license_expression(self):
        self.assertTrue(policy.license_ok('(MIT OR GPL-3.0-only) AND Apache-2.0', 'x', []))
        self.assertFalse(policy.license_ok('MIT AND GPL-3.0-only', 'x', []))
        self.assertFalse(policy.license_ok('MIT OR', 'x', []))
        self.assertFalse(policy.license_ok('UNKNOWN', 'x', []))
        self.assertTrue(policy.license_ok('UNKNOWN', 'x', [{'package_or_component':'x','license_or_advisory_id':'UNKNOWN'}]))
        for identifier in ('BlueOak-1.0.0', '0BSD', 'Unlicense', 'CC-BY-4.0', 'MPL-2.0'):
            self.assertTrue(policy.license_ok(identifier, 'dependency', []))
        self.assertFalse(policy.license_ok('UNKNOWN', 'other', [{'package_or_component':'x','license_or_advisory_id':'UNKNOWN'}]))

    def test_missing_manifest_license_requires_exact_mit_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            package = root / 'node_modules/example'
            package.mkdir(parents=True)
            (package / 'package.json').write_text(json.dumps({'name': 'example', 'version': '1.0.0'}))
            (root / 'package-lock.json').write_text(json.dumps({'lockfileVersion': 3, 'packages': {'': {}, 'node_modules/example': {'version': '1.0.0'}}}))
            license_path = package / 'LICENSE'
            mit = Path('tests/fixtures/typescript-license/MIT').read_text()
            self.assertFalse(policy.licenses(root, [])[0]['allowed'])
            for header in ('Copyright Brian White. All rights reserved.',
                           'Copyright (c) 2020-2024 Example Authors',
                           'MIT License\n\n© 2025 Example Authors'):
                license_path.write_text(mit.replace('Copyright Brian White. All rights reserved.', header))
                finding = policy.licenses(root, [])[0]
                self.assertTrue(finding['allowed'])
                self.assertEqual(finding['license'], 'MIT')
                self.assertIsNone(finding['declared_license'])
                self.assertEqual(finding['license_source'], 'verified-license-file')
                self.assertEqual(len(finding['license_files'][0]['sha256']), 64)
            license_path.write_text(mit.replace('without restriction', 'subject to restrictions'))
            self.assertFalse(policy.licenses(root, [])[0]['allowed'])
            license_path.write_text(mit + '\nAdditional restrictions apply.\n')
            self.assertFalse(policy.licenses(root, [])[0]['allowed'])
            license_path.write_text('Licensed under a different license.')
            self.assertFalse(policy.licenses(root, [])[0]['allowed'])
            license_path.write_text(mit)
            (package / 'LICENSE.txt').write_text('Different additional license conditions.')
            self.assertFalse(policy.licenses(root, [])[0]['allowed'])

    def test_mutation_boundaries_and_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'src').mkdir()
            source = root / 'src/a.ts'
            source.write_text('export const value = 1;')
            def mutant(i):
                return {'mutatorName': 'NumberLiteral', 'replacement': str(i),
                        'location': {'start': {'line': 1, 'column': i + 1}, 'end': {'line': 1, 'column': i + 2}}}
            expected = [mutant(i) for i in range(5)]
            def report(statuses):
                return {'files': {'src/a.ts': {'mutants': [dict(item, status=status) for item, status in zip(expected, statuses)]}}}
            with patch.object(policy, 'mutation_inventory', return_value={source.resolve(): expected}):
                self.assertTrue(policy.mutation_ok(report(['Killed'] * 4 + ['Survived']), root))
                self.assertFalse(policy.mutation_ok(report(['Killed'] * 3 + ['Survived'] * 2), root))
                self.assertFalse(policy.mutation_ok(report([]), root))
                self.assertFalse(policy.mutation_ok(report(['Killed'] * 4), root))
                self.assertFalse(policy.mutation_ok(report(['Killed'] * 4 + ['Ignored']), root))
                self.assertFalse(policy.mutation_ok(report(['Killed'] * 4 + ['RuntimeError']), root))
                self.assertFalse(policy.mutation_ok(report(['Killed'] * 4 + ['Mystery']), root))
                duplicate = report(['Killed'] * 5)
                duplicate['files']['src/a.ts']['mutants'][-1] = duplicate['files']['src/a.ts']['mutants'][0]
                self.assertFalse(policy.mutation_ok(duplicate, root))
            equivalent = [mutant(0), mutant(0), mutant(1), mutant(2), mutant(3)]
            equivalent_report = {'files': {'src/a.ts': {'mutants': [dict(item, status=status) for item, status in zip(equivalent, ['Killed'] * 4 + ['Survived'])]}}}
            with patch.object(policy, 'mutation_inventory', return_value={source.resolve(): equivalent}):
                self.assertTrue(policy.mutation_ok(equivalent_report, root))
                equivalent_report['files']['src/a.ts']['mutants'].pop()
                self.assertFalse(policy.mutation_ok(equivalent_report, root))
            missing = root / 'src/b.ts'
            missing.write_text('export const other = 2;')
            with patch.object(policy, 'mutation_inventory', return_value={source.resolve(): expected, missing.resolve(): [mutant(0)]}):
                self.assertFalse(policy.mutation_ok(report(['Killed'] * 4 + ['Survived']), root))
            with patch.object(policy, 'mutation_inventory', return_value={source.resolve(): expected, missing.resolve(): []}):
                exemptions = []
                self.assertTrue(policy.mutation_ok(report(['Killed'] * 4 + ['Survived']), root, exemptions))
                self.assertEqual(exemptions, ['src/b.ts'])
            with patch.object(policy, 'mutation_inventory', side_effect=ValueError('analyzer failed')):
                self.assertFalse(policy.mutation_ok(report(['Killed']), root))

    def test_integration_requires_actual_passing_assertions(self):
        def suite(name, status='passed'): return {'name':name,'assertionResults':[{'status':status}]}
        good = {'testResults':[suite('test/postgres.integration.test.ts'), suite('test/rabbitmq.integration.test.ts')]}
        self.assertTrue(policy.integration_ok(good))
        self.assertFalse(policy.integration_ok({'testResults':[suite('test/postgres.test.ts')]}))
        self.assertFalse(policy.integration_ok({'testResults':[suite('postgres', 'pending'), suite('rabbitmq')]}))

    def test_security_retains_and_checks_severity(self):
        result = {'Results':[{'Vulnerabilities':[{'PkgName':'dep','VulnerabilityID':'CVE-1','Severity':'HIGH'}]}]}
        self.assertFalse(policy.security_ok(result, []))
        self.assertTrue(policy.security_ok(result, [{'package_or_component':'dep','license_or_advisory_id':'CVE-1'}]))
        self.assertFalse(policy.security_ok({'Results':[{'Vulnerabilities':[{}]}]}, []))
    def test_exception_schema_and_expiry(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / '.quality-exceptions.json'
            record = {'package_or_component': 'dep', 'license_or_advisory_id': 'GPL-3.0-only',
                      'reason': 'reason', 'approving_owner': 'owner',
                      'compensating_controls': 'control', 'expiry': '2000-01-01'}
            path.write_text(json.dumps([record]))
            with self.assertRaises(ValueError): policy.exceptions_for(root)
            record['expiry'] = '2999-02-30'
            path.write_text(json.dumps([record]))
            with self.assertRaises(ValueError): policy.exceptions_for(root)
            record['expiry'] = '2999-01-01'
            path.write_text(json.dumps([record]))
            self.assertEqual(policy.exceptions_for(root), [record])

    def test_optional_and_nested_lock_packages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            installed = root / 'node_modules/@scope/parent/node_modules/dep'
            installed.mkdir(parents=True)
            (installed / 'package.json').write_text(json.dumps({'name': 'dep', 'version': '1.0.0', 'license': 'MIT'}))
            def artifact(declared='ISC', link=False, oversized=False):
                data = b'x' * (1024 * 1024 + 1) if oversized else json.dumps({'name': '@scope/native', 'version': '2.0.0', 'license': declared}).encode()
                buffer = io.BytesIO()
                with tarfile.open(fileobj=buffer, mode='w') as tar:
                    member = tarfile.TarInfo('package/package.json')
                    if link:
                        member.type = tarfile.SYMTYPE
                        member.linkname = '/etc/passwd'
                        tar.addfile(member)
                    else:
                        member.size = len(data)
                        tar.addfile(member, io.BytesIO(data))
                return gzip.compress(buffer.getvalue(), mtime=0)
            valid = artifact()
            digest = hashlib.sha512(valid).digest()
            optional = {'version': '2.0.0', 'optional': True, 'license': 'ISC',
                        'resolved': 'https://registry.npmjs.org/@scope/native/-/native-2.0.0.tgz',
                        'integrity': 'sha512-' + base64.b64encode(digest).decode()}
            packages = {'': {}, 'node_modules/@scope/parent/node_modules/dep': {'version': '1.0.0'},
                        'node_modules/@scope/native': optional}
            lock = root / 'package-lock.json'
            def save_lock(): lock.write_text(json.dumps({'lockfileVersion': 3, 'packages': packages}))
            save_lock()
            cache = root / 'npm-cache'
            key = digest.hex()
            cached = cache / '_cacache/content-v2/sha512' / key[:2] / key[2:4] / key[4:]
            cached.parent.mkdir(parents=True)
            cached.write_bytes(valid)
            with patch.dict(os.environ, {'npm_config_cache': str(cache)}), patch.object(policy.urllib.request, 'build_opener', side_effect=AssertionError('unexpected network')):
                findings = policy.licenses(root, [])
            self.assertEqual([f['package'] for f in findings], ['dep', '@scope/native'])
            self.assertTrue(all(f['allowed'] for f in findings))
            self.assertEqual(findings[1]['license_source'], 'integrity-verified-optional-tarball')
            cached.write_bytes(valid + b'corrupt')
            with patch.dict(os.environ, {'npm_config_cache': str(cache)}):
                findings = policy.licenses(root, [])
            self.assertFalse(findings[1]['allowed'])
            self.assertEqual(findings[1]['verification_error'], 'optional-artifact-verification-failed')
            with patch.dict(os.environ, {'npm_config_cache': str(cache)}):
                self.assertFalse(policy.licenses(root, [{'package_or_component': '@scope/native', 'license_or_advisory_id': 'ISC'}])[1]['allowed'])
            cached.write_bytes(valid)
            optional['license'] = 'MIT'
            save_lock()
            with patch.dict(os.environ, {'npm_config_cache': str(cache)}):
                finding = policy.licenses(root, [])[1]
            self.assertFalse(finding['allowed'])
            self.assertEqual(finding['verification_error'], 'dependency-license-mismatch')
            self.assertEqual(finding['license'], 'ISC')
            optional['integrity'] = 'sha1-unsupported'
            save_lock()
            self.assertFalse(policy.licenses(root, [])[1]['allowed'])
            linked = artifact(link=True)
            optional['integrity'] = 'sha512-' + base64.b64encode(hashlib.sha512(linked).digest()).decode()
            save_lock()
            with patch.object(policy, 'open_optional_tarball', return_value=(io.BytesIO(linked), None)):
                self.assertFalse(policy.licenses(root, [])[1]['allowed'])
            oversized = artifact(oversized=True)
            optional['integrity'] = 'sha512-' + base64.b64encode(hashlib.sha512(oversized).digest()).decode()
            save_lock()
            with patch.object(policy, 'open_optional_tarball', return_value=(io.BytesIO(oversized), None)):
                self.assertFalse(policy.licenses(root, [])[1]['allowed'])
            packages['node_modules/@scope/parent/node_modules/dep']['license'] = 'MIT'
            save_lock()
            (installed / 'package.json').write_text(json.dumps({'name': 'dep', 'version': '1.0.0', 'license': 'GPL-3.0-only'}))
            with self.assertRaises(ValueError): policy.licenses(root, [])

        self.assertFalse(policy.security_ok({}, []))

    def test_verified_optional_cache_is_atomic_and_reports_only_fetch_identity(self):
        def tarball(name):
            manifest = json.dumps({'name': name, 'version': '2.0.0', 'license': 'ISC'}).encode()
            data = io.BytesIO()
            with tarfile.open(fileobj=data, mode='w') as tar:
                item = tarfile.TarInfo('package/package.json')
                item.size = len(manifest)
                tar.addfile(item, io.BytesIO(manifest))
            return gzip.compress(data.getvalue(), mtime=0)
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            valid = tarball('@scope/native')
            digest = hashlib.sha512(valid).digest()
            metadata = {'license': 'ISC', 'resolved': 'https://registry.npmjs.org/@scope/native/-/native-2.0.0.tgz',
                        'integrity': 'sha512-' + base64.b64encode(digest).decode()}
            path = cache / 'verified-optional/sha512' / digest.hex()
            output = io.StringIO()
            with patch.dict(os.environ, {'npm_config_cache': str(cache)}), patch.object(policy.urllib.request, 'build_opener') as opener:
                opener.return_value.open.return_value = io.BytesIO(valid)
                with redirect_stdout(output):
                    self.assertEqual(policy.optional_manifest(metadata, '@scope/native', '2.0.0')['license'], 'ISC')
                self.assertIn('@scope/native', output.getvalue())
                self.assertIn('2.0.0', output.getvalue())
                self.assertNotIn('registry.npmjs.org', output.getvalue())
                self.assertEqual(path.read_bytes(), valid)
                opener.reset_mock()
                self.assertEqual(policy.optional_manifest(metadata, '@scope/native', '2.0.0')['license'], 'ISC')
                opener.assert_not_called()
                path.write_bytes(valid + b'tampered')
                with self.assertRaises(ValueError): policy.optional_manifest(metadata, '@scope/native', '2.0.0')
                opener.assert_not_called()
                bad_identity = tarball('other')
                bad_digest = hashlib.sha512(bad_identity).digest()
                metadata['integrity'] = 'sha512-' + base64.b64encode(bad_digest).decode()
                opener.return_value.open.return_value = io.BytesIO(bad_identity)
                with redirect_stdout(io.StringIO()), self.assertRaises(ValueError):
                    policy.optional_manifest(metadata, '@scope/native', '2.0.0')
                self.assertFalse((cache / 'verified-optional/sha512' / bad_digest.hex()).exists())
                self.assertFalse(list((cache / 'verified-optional/sha512').glob('.partial-*')))
                incomplete_digest = hashlib.sha512(b'incomplete-fixture').digest()
                metadata['integrity'] = 'sha512-' + base64.b64encode(incomplete_digest).decode()
                opener.return_value.open.side_effect = OSError('interrupted transfer')
                with redirect_stdout(io.StringIO()), self.assertRaises(OSError):
                    policy.optional_manifest(metadata, '@scope/native', '2.0.0')
                self.assertFalse((cache / 'verified-optional/sha512' / incomplete_digest.hex()).exists())

if __name__ == '__main__': unittest.main()
