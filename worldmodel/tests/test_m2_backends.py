from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from worldmodel.ml.m2_backends import candidate_service
from worldmodel.ml.m2_dataset import _recipes
from worldmodel.ml.m2_experts import CLUSTERS, ExpertConfig, M2Predictor
from worldmodel.chunks.generator_ref import generate_chunk
from worldmodel.schema.world_state import WorldKey


class M2BackendTests(unittest.TestCase):
    def test_six_weight_contracts_are_loaded_by_the_normal_service(self):
        recipes = _recipes(CLUSTERS, expanded=True)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for cluster, recipe in recipes.items():
                config = ExpertConfig(cluster, len(recipe.features), len(recipe.targets), 3, 2, 2, 4)
                weights = {key: np.zeros(size, dtype=np.float16) for key, size in config.parameter_shapes.items()}
                M2Predictor(config, weights).save(root / f'{cluster}.safetensors')
            service, trace = candidate_service(root)
            self.addCleanup(service.close)
            # 在普通远野生成真实地形。神手谷的地标固定边界可以完全由地理底图给出。
            position = [8256., 140., 8256.]
            result = service.handle({'op': 'start', 'ruleset': 'm2', 'active_radius': 0,
                                     'position': position, 'm2_world': {'geography': True}})
            self.assertEqual(result['modules'], {cluster: f'm2-{cluster.lower()}' for cluster in CLUSTERS})
            service.query({'op': 'm2_geography', 'position': position})
            step = service.handle({'op': 'step', 'actions': [{'kind': 'weather', 'vector': [.9, 0., 0.]}]})
            self.assertEqual(step['tick'], 1)
            summary = trace.summary()
            self.assertEqual(set(summary['checkpoints']), set(CLUSTERS))
            self.assertEqual(set(summary['executed_clusters']), {'G', 'A', 'B', 'C'})
            self.assertTrue(all(probe['timeline'] == 1 for probe in summary['step_activation']['samples']))

    def test_missing_weights_are_rejected_before_world_start(self):
        with TemporaryDirectory() as directory, self.assertRaisesRegex(ValueError, '缺少权重'):
            candidate_service(Path(directory))

    def test_m1_layout_preserves_legacy_colliders_and_runs_candidate_geography(self):
        recipe = _recipes(('G',), expanded=True)['G']
        config = ExpertConfig('G', len(recipe.features), len(recipe.targets), 3, 2, 2, 4)
        parameters = {key: np.zeros(size, dtype=np.float16) for key, size in config.parameter_shapes.items()}

        def legacy(key, coord):
            terrain = generate_chunk(key, coord)
            return replace(terrain, height=terrain.height + 7.)

        with TemporaryDirectory() as directory:
            path = Path(directory) / 'G.safetensors'
            M2Predictor(config, parameters).save(path)
            service, trace = candidate_service({'G': path}, allow_partial=True, m1_layout=True, m1_terrain=legacy)
            self.addCleanup(service.close)
            key = WorldKey(4611686020453509204)
            frame = service.handle({'op': 'start', 'seed': key.seed, 'active_radius': 0})
            self.assertEqual(frame['modules']['G'], 'm2-g')
            self.assertAlmostEqual(frame['base_collision_height'], legacy(key, (0, 0)).height[16, 16])
            self.assertGreater(trace.summary(sample_limit=0)['routes']['G']['calls'], 0)
