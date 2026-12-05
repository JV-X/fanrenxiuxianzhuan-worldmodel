from hashlib import sha256
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from worldmodel.exams import grader
from worldmodel.exams.seeds import SeedPool


class FrozenExamTests(unittest.TestCase):
    def test_frozen_case_rules_cover_the_m1_specification(self):
        root = Path(__file__).resolve().parents[2]
        specification = (root / 'M1自然物理与无限世界规则规格书.md').read_text(encoding='utf-8')
        required = set(re.findall(r'^\| \*\*`(R\d{2}-\d{2})`', specification, re.M))
        manifest = grader.load_manifest()
        rule_ids = {rule for group in manifest['groups'] for case in group['cases'] for rule in case['rules']}
        self.assertEqual(len(required), 66)
        self.assertEqual(rule_ids, required)

    def test_natural_phenomena_run_through_production_reference(self):
        from worldmodel.exams.scenarios import run_case

        manifest = grader.load_manifest()
        missing_rules = {'R01-03', 'R02-01', 'R05-01', 'R06-05', 'R06-07'}
        tested = set()
        for group in manifest['groups']:
            if group['mode'] != 'offline':
                continue
            for case in group['cases']:
                rules = missing_rules.intersection(case['rules'])
                if not rules:
                    continue
                with self.subTest(case=case['id']):
                    results = grader.evaluate_checks(case['checks'], run_case(case))
                    self.assertEqual([check for check in results if not check['passed']], [])
                tested.update(rules)
        self.assertEqual(tested, missing_rules)

    def test_manifest_keeps_offline_and_unity_cases_in_frozen_namespace(self):
        manifest = grader.load_manifest()
        self.assertEqual([group['id'] for group in manifest['groups']], list(range(1, 9)))
        self.assertEqual([group['mode'] for group in manifest['groups']], ['offline'] * 7 + ['unity'])
        cases = [case for group in manifest['groups'] for case in group['cases']]
        self.assertTrue(all(case['seed'] >> 61 == SeedPool.FROZEN for case in cases))
        self.assertEqual(len({case['seed'] for case in cases}), len(cases))
        self.assertEqual(len({case['layout_family'] for case in cases}), len(cases))

    def test_manifest_rejects_changed_content_before_parsing(self):
        with TemporaryDirectory() as directory:
            fixture = Path(directory) / 'manifest.json'
            checksum = fixture.with_suffix('.sha256')
            original = b'{"groups": []}\n'
            checksum.write_text(sha256(original).hexdigest(), encoding='ascii')
            fixture.write_bytes(original.replace(b'[]', b'[8]'))
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                grader.load_manifest(fixture)

    def test_grader_rejects_missing_or_nonfinite_metrics_and_counts_critical_errors(self):
        checks = [
            {'metric': 'leaks', 'op': 'eq', 'value': 0, 'critical': True, 'criterion': '零泄漏'},
            {'metric': 'speed', 'op': 'ge', 'value': 1, 'critical': False, 'criterion': '速度足够'},
            {'metric': 'events', 'op': 'eq', 'value': 0, 'critical': True, 'criterion': '零幽灵事件'},
        ]
        result = grader.evaluate_checks(checks, {'speed': float('nan'), 'events': 1})
        self.assertEqual([check['passed'] for check in result], [False, False, False])
        self.assertIsNone(result[0]['actual'])
        self.assertIsNone(result[1]['actual'])
        self.assertEqual(sum(check['critical'] for check in result if not check['passed']), 2)

    def test_script_integrity_catches_modified_source_hash(self):
        manifest = grader.load_manifest()
        grader.verify_scenarios(manifest)
        manifest['code_hashes']['scenarios.py'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            grader.verify_scenarios(manifest)

    def test_unity_playthrough_remains_pending_without_an_offline_grade(self):
        report = grader.grade_exam({8})
        self.assertEqual(report['offline_status'], 'pending')
        self.assertIsNone(report['pass_rate'])
        self.assertFalse(report['offline_complete'])
        self.assertEqual(report['groups'][0]['status'], 'pending_s3')
        self.assertGreaterEqual(len(report['groups'][0]['cases'][0]['steps']), 5)

    def test_group_one_checks_the_candidate_generator_instead_of_the_reference(self):
        from dataclasses import replace

        from worldmodel.chunks.generator_ref import generate_chunk

        def missing_roads(key, coordinate):
            tile = generate_chunk(key, coordinate)
            return replace(tile, road_centerline=())

        report = grader.grade_exam({1}, generator=missing_roads)
        checks = {
            check['metric']: check
            for case in report['groups'][0]['cases']
            for check in case['checks']
        }
        self.assertFalse(checks['road_connected']['actual'])
        self.assertFalse(checks['road_connected']['passed'])
        self.assertTrue(checks['reload_exact']['passed'])
        self.assertEqual(checks['new_chunks']['actual'], 10)
