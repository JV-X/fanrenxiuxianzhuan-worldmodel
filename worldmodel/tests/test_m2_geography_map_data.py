from collections import defaultdict
from math import hypot
import unittest

import numpy as np

from worldmodel.chunks.m2_geography import M2_BIOMES, STAR_SEA_CENTER_XZ, geography_at
from worldmodel.exams.m2_grader import m2_seed_for
from worldmodel.schema.world_state import WorldKey


class GeographyMapDataTests(unittest.TestCase):
    def test_new_map_supervision_keeps_the_139_original_inputs_and_adds_water_bed(self):
        from worldmodel.ml.m2_geography_features import G_MAP_FEATURES, G_MAP_TARGETS, geography_features
        from worldmodel.ml.m2_geography_map_data import geography_map_frames

        key = WorldKey(92)
        x, z = STAR_SEA_CENTER_XZ
        points = [(x, -10., z), (64., 40., 64.), (1216., 62., 256.)]
        rows = geography_map_frames(key, {"positions": points})
        self.assertEqual(len(G_MAP_FEATURES), 139)
        self.assertEqual(G_MAP_TARGETS[-1], "seafloor_cut_m")
        self.assertEqual(len(rows[0]["targets"]), 12)
        for (x, y, z), row in zip(points, rows, strict=True):
            np.testing.assert_allclose(row["features"], geography_features(key, x, z, y=y))
            reference = geography_at(key, (x, y, z))
            names = (*M2_BIOMES, "spirit_background", "spirit_vein", "spirit_eye")
            expected = [reference.get(name, reference["biome_weights"].get(name)) for name in names]
            np.testing.assert_allclose(row["targets"][:-1], expected, rtol=1e-12, atol=1e-12)
        self.assertAlmostEqual(rows[0]["targets"][-1], rows[0]["features"][3] - geography_at(key, points[0])["seabed_m"])
        self.assertEqual(rows[1]["targets"][-1], 0.)

    def test_holdout_layout_has_new_wild_anchors_dry_and_deep_tiles_and_spirit_boundaries(self):
        from worldmodel.ml.m2_geography_features import G_MAP_FEATURES
        from worldmodel.ml.m2_geography_map_data import geography_map_configuration, geography_map_frames

        routes = defaultdict(set)
        anchors = defaultdict(set)
        for split in ("training", "development"):
            for index in range(4):
                key = WorldKey(m2_seed_for(split, 790_060 + index))
                layout, configuration = geography_map_configuration(split, key.seed)
                rows = geography_map_frames(key, configuration)
                targets = np.array([row["targets"] for row in rows])
                self.assertGreater(targets[:, -1].max(), 60.)
                self.assertEqual(targets[:, -1].min(), 0.)
                self.assertGreater(targets[:, -2].max(), .4)
                self.assertTrue(np.any((targets[:, -3] > 0.) & (targets[:, -2] == 0.)))
                routes[split].add(layout)
                begin = G_MAP_FEATURES.index("anchor_sw_pine-valley")
                for row in rows:
                    x, _, z = row["features"][:3]
                    if hypot(x, z) > 12_000.:
                        anchors[split].add(tuple(row["features"][begin:begin + 32]))
        self.assertFalse(routes["training"] & routes["development"])
        self.assertGreaterEqual(len(anchors["development"] - anchors["training"]), 12)
