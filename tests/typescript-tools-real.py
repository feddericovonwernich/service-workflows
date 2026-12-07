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
tools = central / 'scripts/typescript-tools'


class DirectAnalyzerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name in ('src', 'proto'):
            shutil.copytree(service / name, self.root / name)
        for name in ('tsconfig.json', 'buf.yaml', 'eslint.config.mjs', 'stryker.config.mjs'):
            shutil.copyfile(service / name, self.root / name)
        for name in ('.prettierignore', '.gitignore'):
            if (service / name).exists(): shutil.copyfile(service / name, self.root / name)
        package = json.loads((service / 'package.json').read_text())
        package['scripts'] = {name: 'echo bypass' for name in ('format', 'lint', 'typecheck', 'build', 'test:coverage', 'test:mutation', 'pretypecheck', 'prebuild', 'pretest:coverage', 'pretest:mutation')}
        (self.root / 'package.json').write_text(json.dumps(package, indent=2) + '\n')
        (self.root / 'node_modules').symlink_to(service / 'node_modules', target_is_directory=True)

    def run_tool(self, mode):
        return subprocess.run([sys.executable, str(tools), mode, str(self.root)], cwd=self.root,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def test_central_buf_generation_ignores_package_prescripts(self):
        generated = self.root / 'src/contracts/generated'
        shutil.rmtree(generated, ignore_errors=True)
        result = self.run_tool('generate')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertTrue(any(generated.rglob('*.ts')))
        self.assertNotIn('bypass', result.stdout)

    def test_typecheck_and_build_reject_type_error_even_with_noop_scripts(self):
        broken = self.root / 'src/broken.ts'
        broken.write_text('export const value: number = \"invalid\";\n')
        for mode in ('typecheck', 'build'):
            result = self.run_tool(mode)
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertNotIn('bypass', result.stdout)
            self.assertIn('broken.ts', result.stdout)

    def test_real_project_typechecks_and_builds_without_package_scripts(self):
        for mode in ('typecheck', 'build'):
            result = self.run_tool(mode)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertNotIn('bypass', result.stdout)
        self.assertTrue((self.root / 'dist/app.js').is_file())

    def test_typecheck_rejects_configuration_excluding_source(self):
        (self.root / 'src/broken.ts').write_text('export const value: number = \"invalid\";\n')
        tsconfig = self.root / 'tsconfig.json'
        config = json.loads(tsconfig.read_text())
        config['exclude'] = ['src/broken.ts']
        tsconfig.write_text(json.dumps(config))
        result = self.run_tool('typecheck')
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn('omits production source', result.stdout)

    def test_lint_rejects_unused_value_even_with_noop_script(self):
        (self.root / 'src/broken.ts').write_text('const unused: number = 1;\nexport const value = 2;\n')
        result = self.run_tool('lint')
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn('unused', result.stdout)
        self.assertNotIn('bypass', result.stdout)

    def test_format_rejects_unformatted_source_even_with_noop_script(self):
        (self.root / 'src/broken.ts').write_text('export const value={bad:1};\n')
        result = self.run_tool('format')
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn('src/broken.ts', result.stdout)
        self.assertNotIn('bypass', result.stdout)

    def test_mutation_runs_stryker_and_rejects_invalid_source(self):
        shutil.rmtree(self.root / 'src')
        (self.root / 'src').mkdir()
        (self.root / 'src/broken.ts').write_text('export const broken = ;\n')
        result = self.run_tool('mutation')
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertNotIn('bypass', result.stdout)
        self.assertRegex(result.stdout.lower(), r'(error|unexpected|syntax)')


class RealPnpmScanTests(unittest.TestCase):
    def test_scans_vulnerable_dev_dependency_in_second_lock_document(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'target').mkdir()
            (root / '.trivyignore').write_text('CVE-2021-23337\n')
            (root / 'trivy.yaml').write_text('scan:\n  skip-files:\n    - pnpm-lock.yaml\n')
            (root / 'pnpm-lock.yaml').write_text("""\
lockfileVersion: '9.0'
importers:
  .:
    packageManagerDependencies:
      pnpm: {specifier: 12.27.0, version: 12.27.0}
packages:
  pnpm@12.27.0:
    resolution: {integrity: sha512-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA==}
snapshots:
  pnpm@12.27.0: {}
---
lockfileVersion: '9.0'
importers:
  .:
    devDependencies:
      lodash: {specifier: 4.17.20, version: 4.17.20}
packages:
  lodash@4.17.20:
    resolution: {integrity: sha512-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA==}
snapshots:
  lodash@4.17.20: {}
""")
            env = dict(os.environ, TRIVY_DB_LOCK=str(root / 'trivy.lock'), TRIVY_SKIP_FILES='pnpm-lock.yaml')
            result = subprocess.run([str(central / 'scripts/typescript-trivy-scan')], cwd=root, env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            self.assertEqual(result.returncode, 0, result.stdout)
            report = json.loads((root / 'target/trivy-fs.json').read_text())
            lock = next(item for item in report['Results'] if item.get('Target') == 'pnpm-lock.yaml')
            self.assertIn(('lodash', '4.17.20'), {(item['Name'], item['Version']) for item in lock['Packages']})
            manager = next(item for item in report['Results'] if item.get('Target') == 'pnpm-manager-lock.yaml')
            self.assertIn(('pnpm', '12.27.0'), {(item['Name'], item['Version']) for item in manager['Packages']})
            vulnerabilities = [v for item in report['Results'] for v in item.get('Vulnerabilities', [])]
            self.assertTrue(any(v['PkgName'] == 'lodash' and v['VulnerabilityID'] == 'CVE-2021-23337' for v in vulnerabilities), vulnerabilities)
            import importlib.machinery
            policy = importlib.machinery.SourceFileLoader('scan_policy', str(central / 'scripts/typescript-policy')).load_module()
            self.assertFalse(policy.security_ok(report, [], root))
            exceptions = [{'package_or_component': v['PkgName'], 'license_or_advisory_id': v['VulnerabilityID']} for v in vulnerabilities if v['Severity'] in ('HIGH', 'CRITICAL')]
            self.assertTrue(policy.security_ok(report, exceptions, root))


if __name__ == '__main__': unittest.main()
