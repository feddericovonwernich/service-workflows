#!/usr/bin/env python3
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

root = Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader('checks', str(root / 'scripts/typescript-checks'))
spec = importlib.util.spec_from_loader(loader.name, loader)
checks = importlib.util.module_from_spec(spec)
loader.exec_module(checks)


class FailClosedChecks(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.service = Path(self.temporary.name)
        (self.service / 'target/quality').mkdir(parents=True)
        scripts = self.service / 'scripts'
        scripts.mkdir()
        for name in ('integration', 'architecture', 'contracts'):
            script = scripts / f'quality-{name}'
            script.write_text('#!/bin/sh\nexit 0\n')
            script.chmod(0o755)
            (self.service / 'target/quality' / f'{name}.json').write_text('{"status":"passed","summary":"forged","artifacts":["package.json"]}')

    def test_forged_integration_without_vitest_results_is_rejected(self):
        with self.assertRaises(OSError): checks.integration(self.service)
        (self.service / 'target/quality/vitest-results.json').write_text('{"success":true,"numTotalTests":1,"numPassedTests":1,"testResults":[]}')
        with self.assertRaises(ValueError): checks.integration(self.service)

    def test_forged_architecture_with_missing_analyzer_is_rejected(self):
        with self.assertRaises(OSError): checks.architecture(self.service)

    def test_forged_contract_without_baseline_is_rejected(self):
        with self.assertRaises(ValueError): checks.contracts(self.service)

    def test_only_empty_or_complete_trusted_base_is_accepted(self):
        base = self.service / 'base'
        base.mkdir()
        target = self.service / 'target/quality'
        with patch.dict(os.environ, {'QUALITY_BASE_DIRECTORY': str(base), 'QUALITY_BASE_REVISION': 'none'}):
            info, proto = checks.baseline(self.service, target)
            self.assertEqual(info, {'status': 'initial', 'revision': None})
            self.assertIsNone(proto)
            (base / 'proto').mkdir()
            (base / 'proto/events.proto').write_text('syntax = "proto3";')
            with self.assertRaises(ValueError): checks.baseline(self.service, target)
            (base / 'proto/events.proto').unlink()
            (base / 'src').mkdir()
            (base / 'src/app.ts').write_text('export const app = 1;')
            with self.assertRaises(ValueError): checks.baseline(self.service, target)
        with patch.dict(os.environ, {'QUALITY_BASE_DIRECTORY': str(base / 'missing'), 'QUALITY_BASE_REVISION': 'a' * 40}):
            with self.assertRaises(OSError): checks.baseline(self.service, target)
        with patch.dict(os.environ, {'QUALITY_BASE_DIRECTORY': str(base), 'QUALITY_BASE_REVISION': 'invalid'}):
            with self.assertRaises(ValueError): checks.baseline(self.service, target)


if __name__ == '__main__': unittest.main()
