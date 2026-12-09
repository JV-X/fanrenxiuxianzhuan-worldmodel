import json
from pathlib import Path
import tempfile
import unittest

from tools.asset_pipeline import s4_library_integrity as integrity


class PropLibraryReceiptTests(unittest.TestCase):
    def test_default_requires_spirit_pouch_on_each_lod(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / 'unity-anchor-check-spirit-pouch'
            output.mkdir()
            receipt = output / 'unity-prop-anchor-check.json'
            receipt.write_text(json.dumps({'spiritPouches': [
                {'lod': 0, 'passed': True},
                {'lod': 1, 'passed': True},
                {'lod': 2, 'passed': False},
            ]}), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, '灵兽袋须通过三档'):
                integrity.props(root)


class CrowdLibraryReceiptTests(unittest.TestCase):
    def test_checks_every_lod_against_current_blender_handoff(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            handoff = root / 'crowd-report.json'
            handoff.write_text('{}', encoding='utf-8')
            receipt = root / 'unity-library-check' / 'unity-library-check.json'
            receipt.parent.mkdir()
            variants = {
                'disciple': {'levels': [
                    {'sha256': f'source-{lod}', 'triangles': triangles}
                    for lod, triangles in zip(integrity.LEVELS, (80, 60, 40))
                ]}
            }
            levels = []
            for lod, source in zip(integrity.LEVELS, variants['disciple']['levels']):
                levels.append({'lod': lod, 'passed': True, 'passedCount': 1, 'rows': [{
                    'asset': 'disciple', 'passed': True, 'sourceSha256': source['sha256'],
                    'triangles': source['triangles'],
                }]})
            data = {'passed': True, 'passedCount': 3, 'tested': 3,
                    'blenderReportSha256': integrity.digest(handoff), 'levels': levels}
            receipt.write_text(json.dumps(data), encoding='utf-8')
            self.assertEqual(integrity.verify_crowd_library(root, variants), 3)

            levels[2]['rows'][0]['sourceSha256'] = 'an-old-lod'
            receipt.write_text(json.dumps(data), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'LOD2.*disciple'):
                integrity.verify_crowd_library(root, variants)

            levels[2]['rows'].clear()
            receipt.write_text(json.dumps(data), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'LOD2.*覆盖'):
                integrity.verify_crowd_library(root, variants)
