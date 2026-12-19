import copy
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

    def test_pnpm_ignore_scripts_does_not_run_install_hooks(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'package.json').write_text(json.dumps({'name': 'fixture', 'version': '1.0.0', 'scripts': {'postinstall': 'touch hook-ran'}}))
            (root / 'pnpm-lock.yaml').write_text("lockfileVersion: '9.0'\nimporters:\n  .: {}\n")
            subprocess.run(['pnpm', 'install', '--frozen-lockfile', '--ignore-scripts'], cwd=root, check=True, stdout=subprocess.PIPE)
            self.assertFalse((root / 'hook-ran').exists())

class PolicyTests(unittest.TestCase):
    def test_gates_reject_pnpm_hook_before_invoking_pnpm(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'package.json').write_text('{"name":"fixture","version":"1.0.0"}')
            (root / 'pnpm-lock.yaml').write_text("lockfileVersion: '9.0'\nimporters:\n  .: {}\npackages: {}\n")
            (root / '.pnpmfile.cjs').write_text("require('fs').writeFileSync('hook-ran', 'yes'); module.exports = {};\n")
            for gate in ('typescript-quality-gate', 'typescript-mutation-gate'):
                result = subprocess.run([sys.executable, str(Path('scripts', gate).resolve()), str(root), str(root / 'evidence.json')],
                                        env=dict(os.environ, QUALITY_SOURCE_REVISION='a' * 40), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b'unsupported pnpm configuration', result.stderr)
                self.assertFalse((root / 'hook-ran').exists())
            subprocess.run(['pnpm', 'install', '--offline', '--frozen-lockfile', '--ignore-scripts'], cwd=root,
                           check=True, stdout=subprocess.DEVNULL)
            self.assertTrue((root / 'hook-ran').exists(), 'fixture must exercise a real pnpm hook')

    def test_rejects_lockfile_configuration_dependencies_and_parent_hooks(self):
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory)
            root = parent / 'project'
            root.mkdir()
            (root / 'pnpm-lock.yaml').write_text("lockfileVersion: '9.0'\nimporters:\n  .:\n    configDependencies: {evil: 1.0.0}\npackages: {}\n")
            with tempfile.TemporaryDirectory() as home:
                with self.assertRaises(ValueError): policy.pnpm_environment(root, Path(home))
                (root / 'pnpm-lock.yaml').write_text("lockfileVersion: '9.0'\nimporters:\n  .: {}\npackages: {}\n")
                (parent / '.pnpmfile.cjs').write_text('throw Error("unsafe")')
                with self.assertRaises(ValueError): policy.pnpm_environment(root, Path(home))

    def test_pnpm_environment_isolates_user_configuration_and_keeps_store_and_proxy(self):
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as home:
            with patch.dict(os.environ, {'npm_config_pnpmfile': '/unsafe/hook.cjs',
                                         'PNPM_HOME': '/unsafe', 'NODE_OPTIONS': '--require=/unsafe/hook.cjs',
                                         'npm_config_store_dir': '/ignored/store', 'QUALITY_PNPM_STORE': '/safe/store', 'HTTPS_PROXY': 'http://proxy:8080'}):
                env = policy.pnpm_environment(Path(directory), Path(home))
                self.assertEqual(policy.pnpm_install()[-2:], ['--store-dir', '/safe/store'])
            self.assertNotIn('npm_config_pnpmfile', env)
            self.assertNotIn('PNPM_HOME', env)
            self.assertNotIn('NODE_OPTIONS', env)
            self.assertEqual(env['HOME'], home)
            self.assertNotIn('npm_config_store_dir', env)
            self.assertEqual(env['HTTPS_PROXY'], 'http://proxy:8080')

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

    def test_pnpm_lock_includes_manager_and_project_documents(self):
        integrity = 'sha512-' + base64.b64encode(bytes(64)).decode()
        manager = {'lockfileVersion': '9.0', 'importers': {'.': {'packageManagerDependencies': {'pnpm': {'specifier': '12.27.0', 'version': '12.27.0'}}}},
                   'packages': {'pnpm@12.27.0': {'resolution': {'integrity': integrity}}}, 'snapshots': {'pnpm@12.27.0': {}}}
        project = {'lockfileVersion': '9.0', 'packages': {'example@1.0.0': {'resolution': {'integrity': integrity}}},
                   'snapshots': {'example@1.0.0': {}}}
        import yaml
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'pnpm-lock.yaml'
            path.write_text(yaml.safe_dump_all([manager, project]))
            lock = policy.pnpm_lock(path)
            self.assertEqual(set(policy.locked_packages(lock)), {('pnpm', '12.27.0'), ('example', '1.0.0')})
            report = {'Results': [{'Target': 'pnpm-lock.yaml', 'Packages': [{'Name': 'example', 'Version': '1.0.0'}]}]}
            self.assertFalse(policy.security_ok(report, [], Path(directory)))
            report['Results'].append({'Target': 'pnpm-manager-lock.yaml', 'Packages': [{'Name': 'pnpm', 'Version': '12.27.0'}]})
            self.assertTrue(policy.security_ok(report, [], Path(directory)))
            manager['packages']['untrusted@1.0.0'] = {'resolution': {'integrity': integrity}}
            path.write_text(yaml.safe_dump_all([manager, project]))
            with self.assertRaises(ValueError): policy.pnpm_lock(path)

    def test_registry_tarball_accepts_single_named_root_and_rejects_ambiguity(self):
        def archive(members):
            stream = io.BytesIO()
            with tarfile.open(fileobj=stream, mode='w:gz') as tar:
                for filename, content in members:
                    data = content.encode()
                    member = tarfile.TarInfo(filename)
                    member.size = len(data)
                    tar.addfile(member, io.BytesIO(data))
            return stream.getvalue()
        def inspect(data, name, version, license_files=None, integrity=None):
            metadata = {'resolved': 'https://registry.npmjs.org/example/-/example.tgz',
                        'integrity': integrity or 'sha512-' + base64.b64encode(hashlib.sha512(data).digest()).decode()}
            with patch.object(policy, 'open_optional_tarball', return_value=(io.BytesIO(data), None)):
                return policy.optional_manifest(metadata, name, version, license_files)
        for root, name, version in (('chai', '@types/chai', '5.2.3'),
                                    ('mscdex-buildcheck-5715ca3', 'buildcheck', '0.0.7'),
                                    ('mscdex-cpu-features-c6f574c', 'cpu-features', '0.0.10'),
                                    ('mscdex-ssh2-5c506eb', 'ssh2', '1.17.0')):
            manifest = json.dumps({'name': name, 'version': version, 'license': 'MIT'})
            data = archive([(f'./{root}/package.json', manifest), (f'{root}/index.js', '')])
            self.assertEqual(inspect(data, name, version)['license'], 'MIT')
            for extra in (('other/package.json', manifest), (f'{root}/../other', ''), ('/absolute', ''), (f'{root}/package.json', manifest)):
                with self.assertRaises(ValueError): inspect(archive([(f'{root}/package.json', manifest), extra]), name, version)
            with self.assertRaises(ValueError):
                inspect(data, name, version, integrity='sha512-' + base64.b64encode(bytes(64)).decode())
        mit = Path('tests/fixtures/typescript-license/MIT').read_text()
        manifest = json.dumps({'name': '@types/chai', 'version': '5.2.3'})
        files = []
        inspect(archive([('chai/package.json', manifest), ('chai/LICENSE', mit)]), '@types/chai', '5.2.3', files)
        self.assertEqual(files[0]['path'], 'tarball:chai/LICENSE')
        with self.assertRaises(ValueError):
            inspect(archive([('chai/package.json', manifest), ('other/LICENSE', mit)]), '@types/chai', '5.2.3', [])

    def test_missing_manifest_license_requires_exact_mit_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            package = root / 'fixture'
            package.mkdir()
            license_path = package / 'LICENSE'
            mit = Path('tests/fixtures/typescript-license/MIT').read_text()
            def finding():
                buffer = io.BytesIO()
                with tarfile.open(fileobj=buffer, mode='w:gz') as tar:
                    manifest = json.dumps({'name': 'example', 'version': '1.0.0'}).encode()
                    info = tarfile.TarInfo('package/package.json')
                    info.size = len(manifest)
                    tar.addfile(info, io.BytesIO(manifest))
                    for file in package.iterdir():
                        tar.add(file, arcname='package/' + file.name)
                data = buffer.getvalue()
                integrity = 'sha512-' + base64.b64encode(hashlib.sha512(data).digest()).decode()
                (root / 'pnpm-lock.yaml').write_text(f"lockfileVersion: '9.0'\npackages:\n  example@1.0.0:\n    resolution: {{integrity: {integrity}}}\n")
                with patch.object(policy, 'open_optional_tarball', return_value=(io.BytesIO(data), None)):
                    return policy.licenses(root, [])[0]
            self.assertFalse(finding()['allowed'])
            for header in ('Copyright Brian White. All rights reserved.',
                           'Copyright (c) 2020-2024 Example Authors',
                           'MIT License\n\n© 2025 Example Authors'):
                license_path.write_text(mit.replace('Copyright Brian White. All rights reserved.', header))
                finding_result = finding()
                self.assertTrue(finding_result['allowed'])
                self.assertEqual(finding_result['license'], 'MIT')
                self.assertIsNone(finding_result['declared_license'])
                self.assertEqual(finding_result['license_source'], 'verified-license-file')
                self.assertEqual(len(finding_result['license_files'][0]['sha256']), 64)
            license_path.write_text(mit.replace('without restriction', 'subject to restrictions'))
            self.assertFalse(finding()['allowed'])
            license_path.write_text(mit + '\nAdditional restrictions apply.\n')
            self.assertFalse(finding()['allowed'])
            license_path.write_text('Licensed under a different license.')
            self.assertFalse(finding()['allowed'])
            license_path.write_text(mit)
            (package / 'LICENSE.txt').write_text('Different additional license conditions.')
            self.assertFalse(finding()['allowed'])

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

    def test_integration_evidence_is_adapter_coverage_from_tests_outside_unit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'src/adapters/outbound').mkdir(parents=True)
            app, store, broker = root / 'src/app.ts', root / 'src/adapters/outbound/store.ts', root / 'src/adapters/broker.ts'
            for path in (app, store, broker): path.touch()
            def summary(**files):
                lines = {str(path): {'lines': {'covered': c, 'total': t}} for path, (c, t) in files.items()}
                return {'total': {'lines': {'covered': 0, 'total': 1}}, **lines}
            good = {app: (0, 10), store: (45, 50), broker: (40, 50)}
            self.assertEqual(policy.adapter_coverage(summary(**{str(k): v for k, v in good.items()}), root), (85, 100))
            # Container tests cut down to trivial assertions: the adapters are barely run, even if the
            # fast unit tests (measured separately) still cover every line.
            trivial = {str(app): (0, 10), str(store): (2, 50), str(broker): (2, 50)}
            self.assertIsNone(policy.adapter_coverage(summary(**trivial), root))
            self.assertIsNone(policy.adapter_coverage(summary(**{str(store): (40, 40)}), root))
            self.assertIsNone(policy.adapter_coverage(summary(**{str(store): (50, 50), str(broker): (0, 10)}), root))
            self.assertIsNone(policy.adapter_coverage(summary(**{str(store): (81, 50), str(broker): (1, 50)}), root))
            self.assertIsNone(policy.adapter_coverage(summary(**{str(store): (40, 50), str(broker): (40, 50)}), root))
            self.assertIsNone(policy.adapter_coverage(summary(**{str(store): (90, 90), str(broker): (0, 0)}), root))
            broker.write_text('/* v8 ignore start */\nexport const hidden = 1;\n')
            self.assertIsNone(policy.adapter_coverage(summary(**{str(k): v for k, v in good.items()}), root))
            for path in (store, broker): path.unlink()
            self.assertIsNone(policy.adapter_coverage(summary(**{str(app): (10, 10)}), root))
            (root / 'src/adapters/outbound').rmdir()
            (root / 'src/adapters').rmdir()
            self.assertIsNone(policy.adapter_coverage(summary(**{str(app): (10, 10)}), root))

    def test_integration_tests_must_be_stopped_by_missing_docker(self):
        # Records from real Vitest runs of tests/fixtures/typescript-without-docker/test/ through
        # scripts/typescript-test-reporter.mjs, with Docker and in a container with no socket, no network
        # and no passwd entry (stack traces cut, paths made relative to /service).
        fixtures = Path(__file__).resolve().parent / 'fixtures/typescript-without-docker'
        record = lambda name: json.loads((fixtures / f'{name}.json').read_text())
        with_docker, without, vitest = record('with-docker'), record('without-docker'), record('with-docker-vitest')
        check = lambda without_docker, with_record=with_docker: policy.docker_dependent(with_record, without_docker, vitest)
        # Caught: a passing test beside a failed describe hook, and a file that failed for another
        # reason (no user). Credited: a failed file-level hook (both its tests, judged together), a
        # container started at load time, each test that failed itself, both tests named "dup", and a
        # helper that wraps Testcontainers' error as its cause.
        self.assertEqual(check(without), ['b-describe.test.mjs > outside fake', 'e-other.test.mjs > t'])
        # A globalSetup that starts containers stops the whole run.
        self.assertEqual(policy.docker_dependent(record('global-with-docker'), record('global-without-docker'),
                                                 record('global-with-docker-vitest')), [])
        # A file run by two Vitest projects is judged once per project.
        projects = record('projects-with-docker')
        self.assertEqual(policy.docker_dependent(projects, record('projects-without-docker'), record('projects-with-docker-vitest')), [])
        one_passes = record('projects-without-docker')
        next(t for t in one_passes['tests'] if t['project'] == 'two' and t['name'] == 'real')['state'] = 'passed'
        self.assertEqual(policy.docker_dependent(projects, one_passes, record('projects-with-docker-vitest')),
                         ['d-skipif.test.mjs [two] > real'])
        # The record of the integration pass must list what Vitest's report lists.
        for shrunk in ({'modules': [], 'tests': [], 'errors': []},
                       dict(with_docker, tests=[t for t in with_docker['tests'] if t['name'] != 'dup'])):
            self.assertEqual(check(without, shrunk), ["the integration pass's test record does not match its Vitest report"])
        self.assertEqual(policy.docker_dependent(with_docker, without, {}), ['the integration pass produced no Vitest report'])
        # Duplicate names are counted: one "dup" passing is caught.
        once = copy.deepcopy(without)
        next(t for t in once['tests'] if t['name'] == 'dup')['state'] = 'passed'
        self.assertIn('d-skipif.test.mjs > dup', check(once))
        # A failure for any other reason, a missing file and a broken record do not count.
        other = copy.deepcopy(without)
        for test in other['tests']: test['errors'] = ['Error: connect ECONNREFUSED 127.0.0.1:5432']
        self.assertIn('d-skipif.test.mjs > real', check(other))
        gone = copy.deepcopy(without)
        gone['modules'] = [m for m in gone['modules'] if not m['file'].endswith('d-skipif.test.mjs')]
        gone['tests'] = [t for t in gone['tests'] if not t['file'].endswith('d-skipif.test.mjs')]
        self.assertIn('d-skipif.test.mjs > real (not run)', check(gone))
        global_other = record('global-without-docker')
        global_other['errors'] = ['Error: Cannot find module ./setup.mjs']
        self.assertEqual(len(check(global_other)), 10)
        for broken in (None, {}, {'modules': [], 'tests': None, 'errors': []}):
            self.assertEqual(check(broken), ['the run without Docker produced no test record'])
            self.assertEqual(check(without, broken), ['the integration pass produced no test record'])

    def test_security_retains_and_checks_severity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'pnpm-lock.yaml').write_text("lockfileVersion: '9.0'\npackages:\n  dep@1.0.0:\n    resolution: {integrity: sha512-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA==}\n")
            result = {'Results': [{'Target': 'pnpm-lock.yaml', 'Packages': [{'Name': 'dep', 'Version': '1.0.0'}],
                                   'Vulnerabilities': [{'PkgName':'dep','VulnerabilityID':'CVE-1','Severity':'HIGH'}]}]}
            self.assertFalse(policy.security_ok(result, [], root))
            self.assertTrue(policy.security_ok(result, [{'package_or_component':'dep','license_or_advisory_id':'CVE-1'}], root))
            result['Results'][0]['Packages'] = []
            self.assertFalse(policy.security_ok(result, [{'package_or_component':'dep','license_or_advisory_id':'CVE-1'}], root))
            self.assertFalse(policy.security_ok({'Results': []}, [], root))
            self.assertFalse(policy.security_ok({'Results':[{'Vulnerabilities':[{}]}]}, [], root))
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

    def test_optional_tarball_overrides_forged_installed_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            installed = root / 'node_modules/.pnpm/@scope+native@2.0.0/node_modules/@scope/native'
            installed.mkdir(parents=True)
            (installed / 'package.json').write_text(json.dumps({'name': '@scope/native', 'version': '2.0.0', 'license': 'MIT'}))
            def artifact(license='GPL-3.0-only', link=False):
                data = json.dumps({'name': '@scope/native', 'version': '2.0.0', 'license': license}).encode()
                buffer = io.BytesIO()
                with tarfile.open(fileobj=buffer, mode='w:gz') as tar:
                    member = tarfile.TarInfo('package/package.json')
                    if link:
                        member.type = tarfile.SYMTYPE
                        member.linkname = '/etc/passwd'
                        tar.addfile(member)
                    else:
                        member.size = len(data)
                        tar.addfile(member, io.BytesIO(data))
                return buffer.getvalue()
            def findings(data, actual=None, exceptions=()):
                integrity = 'sha512-' + base64.b64encode(hashlib.sha512(data).digest()).decode()
                (root / 'pnpm-lock.yaml').write_text(f"lockfileVersion: '9.0'\npackages:\n  '@scope/native@2.0.0':\n    resolution: {{integrity: {integrity}}}\n    license: MIT\n")
                with patch.object(policy, 'open_optional_tarball', return_value=(io.BytesIO(actual if actual is not None else data), None)):
                    return policy.licenses(root, exceptions)[0]
            forbidden = artifact()
            self.assertFalse(findings(forbidden)['allowed'])
            self.assertEqual(findings(forbidden)['license'], 'GPL-3.0-only')
            self.assertTrue(findings(artifact('ISC'))['allowed'])
            self.assertFalse(findings(forbidden, actual=forbidden + b'corrupt', exceptions=[{'package_or_component':'@scope/native', 'license_or_advisory_id':'GPL-3.0-only'}])['allowed'])
            linked = artifact(link=True)
            self.assertFalse(findings(linked)['allowed'])

        self.assertFalse(policy.security_ok({}, [], Path('.')))

    def test_license_progress_and_verified_cache_work_on_warm_run(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data = io.BytesIO()
            manifest = json.dumps({'name': 'example', 'version': '1.0.0', 'license': 'MIT'}).encode()
            with tarfile.open(fileobj=data, mode='w:gz') as tar:
                member = tarfile.TarInfo('package/package.json')
                member.size = len(manifest)
                tar.addfile(member, io.BytesIO(manifest))
            artifact = data.getvalue()
            integrity = 'sha512-' + base64.b64encode(hashlib.sha512(artifact).digest()).decode()
            (root / 'pnpm-lock.yaml').write_text(f"lockfileVersion: '9.0'\npackages:\n  example@1.0.0:\n    resolution: {{integrity: {integrity}}}\n")
            with patch.dict(os.environ, {'QUALITY_ARTIFACT_CACHE': str(root / 'cache')}), patch.object(policy.urllib.request, 'build_opener') as opener:
                opener.return_value.open.return_value = io.BytesIO(artifact)
                for _ in range(2):
                    output = io.StringIO()
                    with redirect_stdout(output):
                        self.assertTrue(policy.licenses(root, [])[0]['allowed'])
                    self.assertIn('verifying licenses: 0/1', output.getvalue())
                    self.assertIn('verifying licenses: 1/1', output.getvalue())
                    self.assertEqual(opener.call_count, 1)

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
            with patch.dict(os.environ, {'QUALITY_ARTIFACT_CACHE': str(cache)}), patch.object(policy.urllib.request, 'build_opener') as opener:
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
