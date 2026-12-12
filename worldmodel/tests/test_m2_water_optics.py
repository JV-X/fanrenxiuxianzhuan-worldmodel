from dataclasses import replace
from io import StringIO
import json
from math import dist, sqrt
import unittest

import numpy as np

from worldmodel.runtime.service import SimulationService, serve


SEAWARD = [5520., 8., 1200.]


def _pond(generator):
    def generate(key, coord):
        chunk = generator(key, coord)
        return replace(chunk, height=np.full_like(chunk.height, 5.),
                       water_depth=np.full_like(chunk.water_depth, 4.), objects=())

    return generate


def _sloped_water(generator):
    def generate(key, coord):
        chunk = _pond(generator)(key, coord)
        slope = np.linspace(-2.56, 2.56, chunk.height.shape[1])
        return replace(chunk, height=chunk.height + slope)

    return generate


class WaterOpticsProtocolTests(unittest.TestCase):
    def setUp(self):
        self.service = SimulationService()
        self.addCleanup(self.service.close)

    def send(self, op, *, ok=True, **payload):
        output = StringIO()
        serve(self.service, StringIO(json.dumps(dict(op=op, **payload))), output)
        result = json.loads(output.getvalue())
        self.assertEqual(result["ok"], ok, result.get("error"))
        return result

    def start_sea(self, *, position=SEAWARD, **extra):
        scene = {"geography": True, **extra.pop("m2_world", {})}
        return self.send("start", ruleset="m2", seed=91, active_radius=0,
                         position=position, m2_world=scene, **extra)["snapshot"]

    def optics(self, target, **observer):
        return self.send("m2_water_optics", target=target, **observer)["optics"]

    def test_natural_sea_normal_and_grazing_paths_change_physical_shares(self):
        self.start_sea()
        vertical = self.optics([5520, -6, 1200])
        grazing = self.optics([5598, -6, 1200], observer=[5520, 1, 1200])
        self.assertEqual(vertical["channel"], grazing["channel"], "water_surface")
        self.assertEqual(vertical["surface_hit"], [5520, 0, 1200])
        self.assertAlmostEqual(vertical["cos_incidence"], 1.)
        self.assertAlmostEqual(vertical["reflectance"], .02037319)
        self.assertGreater(grazing["reflectance"], .8)
        self.assertLess(grazing["cos_incidence"], .03)
        for row in (vertical, grazing):
            self.assertGreater(row["transmittance"], 0.)
            self.assertLessEqual(row["reflectance"] + row["transmittance"], 1.)
            self.assertAlmostEqual(row["reflectance"] + row["transmittance"], 1.)

    def test_refraction_uses_bent_geometry_and_reverses_between_media(self):
        self.start_sea()
        above, below = [5520, 8, 1200], [5534, -6, 1204]
        forward = self.optics(below, observer=above)
        reversed_ = self.optics(above, observer=below)
        sx, sy, sz = forward["surface_hit"]
        self.assertEqual(sy, 0.)
        self.assertGreater(sx, 5528.)
        self.assertAlmostEqual((sz - 1200) / (sx - 5520), 4 / 14)
        self.assertLess(dist(forward["surface_hit"], reversed_["surface_hit"]), 1e-9)
        self.assertAlmostEqual(forward["reflectance"], reversed_["reflectance"])
        self.assertEqual((reversed_["observer_medium"], reversed_["target_medium"]), ("water", "air"))
        self.assertAlmostEqual(sqrt(1 - forward["cos_incidence"] ** 2),
                               1.333 * sqrt(1 - reversed_["cos_incidence"] ** 2))
        normal = self.optics([5520, -6, 1200], observer=above)
        self.assertAlmostEqual(normal["projected"][1], -6 / 1.333)
        self.assertGreater(forward["projected"][1], normal["projected"][1])

    def test_oblique_ray_reaches_a_target_exactly_on_the_waterline(self):
        self.start_sea()
        below, at_surface = [5520, -6, 1200], [5522, 0, 1200]
        forward = self.optics(at_surface, observer=below)
        reverse = self.optics(below, observer=at_surface)
        self.assertEqual(forward["channel"], "water_surface")
        self.assertEqual(forward["surface_hit"], at_surface)
        self.assertEqual(forward["projected"], at_surface)
        self.assertAlmostEqual(forward["reflectance"], reverse["reflectance"])
        self.assertGreater(forward["transmittance"], .9)

    def test_opaque_baffle_blocks_refracted_ray_away_from_the_straight_chord(self):
        baffle = {"id": "m2:optical-baffle", "material": "rock", "static": True,
                  "pos": [5530., 0., 1200.], "half": [.65, .55, .7]}
        self.start_sea(m2_entities=[baffle])
        blocked = self.optics([5534, -6, 1200])
        clear = self.optics([5534, -6, 1203])
        self.assertEqual(blocked["channel"], "blocked")
        self.assertEqual((blocked["transmittance"], blocked["reflectance"]), (0., 0.))
        self.assertIsNone(blocked["projected"])
        self.assertEqual(clear["channel"], "water_surface")
        self.assertGreater(clear["transmittance"], .9)

    def test_player_and_target_change_from_water_to_air_using_current_position(self):
        self.start_sea(position=[5520., -.02, 1200.])
        target = [5524., 2., 1200.]
        before = self.optics(target)
        self.assertEqual(before["channel"], "water_surface")
        self.assertEqual(self.optics([5524., -2., 1200.])["channel"], "water_direct")
        move = [{"kind": "move", "target": "player", "vector": [0, 1, 0]}]
        for _ in range(2):
            now = self.send("step", actions=move)["snapshot"]
        self.assertGreater(now["player"]["pos"][1], 0)
        after = self.send("m2_water_optics", target=target)
        self.assertEqual(after["tick"], now["tick"])
        self.assertEqual(after["optics"]["channel"], "air_direct")
        self.assertEqual(after["optics"]["projected"], target)
        self.assertEqual((after["optics"]["reflectance"], after["optics"]["transmittance"]), (0., 1.))
        self.assertEqual(self.send("snapshot")["snapshot"], now)

    def test_formation_at_interface_reduces_only_visible_channel_once(self):
        target = [5534., -6., 1200.]
        formation = {"position": [5530., 0., 1200.], "half": [1., 1., 1.], "active": True, "energy": 20}
        self.start_sea()
        clear = self.optics(target)
        for channels, light in (({"visible": .4}, .6), ({"physical": 1., "spirit": 1.}, 1.)):
            with self.subTest(channels=channels):
                self.start_sea(m2_world={"relics": {"formations": {"m2:gate": {**formation, "channels": channels}}}})
                reading = self.optics(target)
                self.assertEqual(reading["channel"], "water_surface")
                self.assertAlmostEqual(reading["transmittance"], clear["transmittance"] * light)
                self.assertAlmostEqual(reading["reflectance"], clear["reflectance"] * light)
        self.start_sea(m2_world={"relics": {
            "formations": {"m2:gate": {**formation, "channels": {"visible": 1.}}}
        }})
        self.assertEqual(self.optics(target)["channel"], "blocked")

    def test_local_water_uses_live_column_and_rejects_the_solid_bed(self):
        self.service = SimulationService(decorate_generators=_pond)
        self.addCleanup(self.service.close)
        self.send("start", ruleset="m2", active_radius=0, position=[64, 12, 64])
        ray = self.optics([65, 6, 64])
        self.assertEqual(ray["channel"], "water_surface")
        self.assertEqual(ray["surface_hit"][1], 9.)
        self.assertEqual(self.optics([65, 4.99, 64])["channel"], "blocked")
        self.assertEqual(self.optics([65, 9, 64])["channel"], "air_direct")

    def test_refraction_crosses_the_local_water_level_at_the_intersection(self):
        self.service = SimulationService(decorate_generators=_sloped_water)
        self.addCleanup(self.service.close)
        self.send("start", ruleset="m2", active_radius=0, position=[55, 12, 64])
        ray = self.optics([70, 6, 64])
        self.assertEqual(ray["channel"], "water_surface")
        x, y, _ = ray["surface_hit"]
        self.assertAlmostEqual(y, 9. + .04 * (x - 64.))

    def test_dry_ground_overrides_ocean_map_and_query_rejects_out_of_range_points(self):
        self.start_sea(flat_ground=2.)
        ray = self.optics([5532, 3, 1200])
        self.assertEqual(ray["channel"], "air_direct")
        self.assertIsNone(ray["surface_hit"])
        self.send("m2_water_optics", ok=False, target=[5664, 3, 1200])
        self.send("m2_water_optics", ok=False, target=[5532, True, 1200])
        self.send("start", flat_ground=0, active_radius=0)
        self.send("m2_water_optics", ok=False, target=[64, 2, 64])
