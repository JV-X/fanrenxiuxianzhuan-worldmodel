import json
from pathlib import Path
import tempfile
import unittest

from tools.asset_pipeline import s4_library_integrity as integrity
from tools.asset_pipeline.s4_crowd_catalog import RECIPES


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
    def test_landmark_rejects_stale_crowd_motion_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            asset = "man-lean-huangfeng-oval-1"
            model = root / "variants" / asset / "LOD0.glb"
            model.parent.mkdir(parents=True)
            model.write_bytes(b"current GLB")
            sha = integrity.digest(model)
            handoff = root / "crowd-report.json"
            handoff.write_text(json.dumps({
                "mother_inputs": {"count": 6},
                "variants": [{"recipe": {"key": asset}, "levels": [
                    {"file": model.relative_to(root).as_posix(), "sha256": sha, "triangles": 42},
                ]}],
            }), encoding="utf-8")
            receipt = root / "unity-player-motion-check.json"
            player = {
                "standalone": True, "graphics": "Metal", "passed": True, "motionPassed": True,
                "blenderReportSha256": integrity.digest(handoff), "assetSha256s": {asset: sha},
                "rows": [{"asset": asset, "sourceSha256": sha, "motion": {"passed": True}}],
            }
            receipt.write_text(json.dumps(player), encoding="utf-8")
            self.assertEqual(integrity.crowd_landmark_sample(root), (model, sha, 42))
            player["rows"][0]["sourceSha256"] = "outdated"
            receipt.write_text(json.dumps(player), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "指纹"):
                integrity.crowd_landmark_sample(root)

    def test_mother_motion_binding_preserves_measurement_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            variants = {
                recipe.key: {'recipe': {'faction': recipe.faction},
                             'levels': [{'sha256': recipe.key}]}
                for recipe in RECIPES
            }
            handoff = root / 'crowd-report.json'
            handoff.write_text('{}', encoding='utf-8')
            expected = integrity.crowd_motion_samples(variants, mother_library=True)
            self.assertEqual(len(expected), 10)
            rows = [{'asset': asset, 'sourceSha256': sha, 'motion': {'passed': False}}
                    for asset, sha in expected.items()]
            report = {'rows': rows, 'motionPassed': False}
            integrity.bind_crowd_motion(report, expected, handoff)
            self.assertFalse(report['motionPassed'])
            self.assertEqual(report['blenderReportSha256'], integrity.digest(handoff))
            self.assertEqual(report['assetSha256s'], expected)

            rows[0]['sourceSha256'] = 'outdated'
            with self.assertRaisesRegex(ValueError, '指纹'):
                integrity.bind_crowd_motion(report, expected, handoff)
            rows.pop(0)
            with self.assertRaisesRegex(ValueError, '覆盖'):
                integrity.bind_crowd_motion(report, expected, handoff)

    def write_receipt(self, root, mesh_counts, *, base_mesh_found=True, toes_mapped=True):
        handoff = root / 'crowd-report.json'
        handoff.write_text('{}', encoding='utf-8')
        variants = {
            asset: {'levels': [
                {'sha256': f'{asset}-{lod}', 'triangles': triangles}
                for lod, triangles in zip(integrity.LEVELS, (80, 60, 40))
            ]}
            for asset in mesh_counts
        }
        levels = []
        for index, lod in enumerate(integrity.LEVELS):
            rows = []
            for asset, source_levels in variants.items():
                rows.append({
                    'asset': asset,
                    'passed': True,
                    'sourceSha256': source_levels['levels'][index]['sha256'],
                    'triangles': source_levels['levels'][index]['triangles'],
                    'skinnedMeshes': mesh_counts[asset],
                    'baseMeshFound': base_mesh_found,
                    'toesMapped': toes_mapped,
                    'allRequired': True,
                    'isHuman': True,
                    'isValid': True,
                })
            levels.append({'lod': lod, 'passed': True, 'passedCount': len(rows), 'rows': rows})
        data = {
            'passed': True,
            'passedCount': len(variants) * len(integrity.LEVELS),
            'tested': len(variants) * len(integrity.LEVELS),
            'blenderReportSha256': integrity.digest(handoff),
            'levels': levels,
        }
        receipt = root / 'unity-library-check' / 'unity-library-check.json'
        receipt.parent.mkdir()
        receipt.write_text(json.dumps(data), encoding='utf-8')
        return variants, levels, receipt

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

            levels[2]['rows'].append({
                'asset': 'disciple', 'passed': True, 'sourceSha256': 'source-LOD2', 'triangles': 39,
            })
            data['passedCount'] = data['tested'] = 3
            receipt.write_text(json.dumps(data), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'LOD2.*disciple'):
                integrity.verify_crowd_library(root, variants)

    def test_mother_library_accepts_one_to_six_skinned_meshes(self):
        for mesh_count in (1, 6):
            with self.subTest(mesh_count=mesh_count), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                variants, _, _ = self.write_receipt(
                    root, {'man-sample': 1, 'woman-sample': mesh_count},
                )
                self.assertEqual(
                    integrity.verify_crowd_library(root, variants, mother_library=True), 6,
                )

    def test_mother_library_rejects_skinned_mesh_counts_outside_range(self):
        for mesh_count in (0, 7):
            with self.subTest(mesh_count=mesh_count), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                variants, _, _ = self.write_receipt(root, {'sample': mesh_count})
                with self.assertRaisesRegex(ValueError, '蒙皮网格数量'):
                    integrity.verify_crowd_library(root, variants, mother_library=True)

    def test_mother_library_rejects_missing_base_mesh_or_toes(self):
        for base_mesh_found, toes_mapped in ((False, True), (True, False)):
            with self.subTest(base_mesh_found=base_mesh_found, toes_mapped=toes_mapped), \
                    tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                variants, _, _ = self.write_receipt(
                    root, {'sample': 1}, base_mesh_found=base_mesh_found, toes_mapped=toes_mapped,
                )
                with self.assertRaisesRegex(ValueError, '主网格或鞋尖映射'):
                    integrity.verify_crowd_library(root, variants, mother_library=True)
