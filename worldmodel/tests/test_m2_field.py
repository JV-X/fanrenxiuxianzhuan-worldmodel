import json
import unittest
from itertools import permutations

from worldmodel.schema.cultivation_field import CultivationField
from worldmodel.schema.units import CHUNK_SIZE_M, chunk_at


def source(kind, position, radius=10, strength=.8):
    return {"kind": kind, "position": position, "radius": radius, "strength": strength}


class CultivationFieldTests(unittest.TestCase):
    def test_empty_field_returns_default_spirit_and_weather_adjusted_moonlight(self):
        field = CultivationField.from_dict({})
        actual = field.sample((0, 0, 0), moon_phase=.8, rain=.25, roof=.5)

        self.assertEqual(list(actual), ["spirit", "demonic", "malice", "miasma", "ghost", "moonlight"])
        self.assertEqual(actual["spirit"], .1)
        for kind in ("demonic", "malice", "miasma", "ghost"):
            self.assertEqual(actual[kind], 0)
        self.assertAlmostEqual(actual["moonlight"], .3)

    def test_source_contribution_decreases_with_three_dimensional_distance(self):
        field = CultivationField.from_dict({"sources": [source("spirit", [0, 0, 0])]})

        for position, expected in [
            ((0, 0, 0), .9),
            ((0, 5, 0), .5),
            ((6, 8, 0), .1),
            ((0, 0, 11), .1),
        ]:
            with self.subTest(position=position):
                actual = field.sample(position, moon_phase=0, rain=0, roof=0)
                self.assertAlmostEqual(actual["spirit"], expected)

    def test_overlapping_sources_are_clamped_independently_by_kind(self):
        field = CultivationField.from_dict({
            "base_spirit": .2,
            "sources": [
                source("spirit", [0, 0, 0], strength=.9),
                source("demonic", [0, 0, 0], strength=.8),
                source("demonic", [0, 0, 0], strength=.7),
                source("malice", [0, 0, 0], strength=.6),
                source("miasma", [0, 0, 0], strength=.4),
                source("ghost", [0, 0, 0], strength=.3),
            ],
        })

        self.assertEqual(field.sample((0, 0, 0), moon_phase=.5, rain=0, roof=0), {
            "spirit": 1, "demonic": 1, "malice": .6, "miasma": .4, "ghost": .3, "moonlight": .5,
        })

    def test_source_declaration_order_does_not_change_sampling(self):
        sources = [source("ghost", [0, 0, 0], strength=value) for value in (.5, 2**-54, 2**-54)]

        for ordering in permutations(sources):
            with self.subTest(ordering=ordering):
                field = CultivationField.from_dict({"sources": list(ordering)})
                actual = field.sample((0, 0, 0), moon_phase=0, rain=0, roof=0)
                self.assertEqual(actual["ghost"], .5000000000000001)

    def test_source_is_continuous_across_chunk_boundary(self):
        field = CultivationField.from_dict({
            "sources": [source("spirit", [CHUNK_SIZE_M - 3, 2, 4])],
        })
        west = (CHUNK_SIZE_M - .001, 2, 4)
        east = (CHUNK_SIZE_M + .001, 2, 4)
        self.assertNotEqual(chunk_at(west[0], west[2]), chunk_at(east[0], east[2]))

        west_spirit = field.sample(west, moon_phase=0, rain=0, roof=0)["spirit"]
        east_spirit = field.sample(east, moon_phase=0, rain=0, roof=0)["spirit"]

        self.assertAlmostEqual(west_spirit, .66008)
        self.assertAlmostEqual(east_spirit, .65992)
        self.assertLessEqual(abs(west_spirit - east_spirit), .01)

    def test_barrier_applies_full_attenuation_interior_and_fades_to_zero_at_edge(self):
        field = CultivationField.from_dict({
            "base_spirit": .8,
            "sources": [source("demonic", [0, 0, 0], radius=100, strength=1)] * 2,
            "barriers": [{"center": [0, 0, 0], "half": [8, 4, 2], "attenuation": .5}],
        })

        for position, expected_spirit, expected_moonlight in [
            ((0, 0, 0), .4, .5),
            ((5, 0, 0), .4, .5),
            ((7, 0, 0), .6, .75),
            ((0, 3.5, 0), .6, .75),
            ((0, 0, 1.75), .6, .75),
            ((0, 3.5, 1.75), .6, .75),
            ((8, 0, 0), .8, 1),
            ((9, 0, 0), .8, 1),
        ]:
            with self.subTest(position=position):
                actual = field.sample(position, moon_phase=1, rain=0, roof=0)
                self.assertAlmostEqual(actual["spirit"], expected_spirit)
                self.assertAlmostEqual(actual["demonic"], expected_moonlight)
                self.assertAlmostEqual(actual["moonlight"], expected_moonlight)

        edge = field.sample((7.999999, 0, 0), moon_phase=1, rain=0, roof=0)
        self.assertLess(abs(edge["spirit"] - .8), 1e-6)

    def test_overlapping_barriers_multiply_independent_of_declaration_order(self):
        barriers = [
            {"center": [0, 0, 0], "half": [8, 4, 2], "attenuation": attenuation}
            for attenuation in (.1, .2, .3)
        ]
        samples = []
        for ordering in permutations(barriers):
            field = CultivationField.from_dict({"barriers": list(ordering)})
            samples.append(field.sample((0, 0, 0), moon_phase=1, rain=0, roof=0))
        self.assertAlmostEqual(samples[0]["moonlight"], .504)
        self.assertTrue(all(sample == samples[0] for sample in samples))

    def test_day_full_roof_full_rain_and_opaque_barrier_each_eliminate_moonlight(self):
        field = CultivationField.from_dict({
            "barriers": [{"center": [10, 0, 0], "half": [1, 1, 1], "attenuation": 1}],
        })

        for position, phase, rain, roof in [
            ((0, 0, 0), 0, 0, 0),
            ((0, 0, 0), 1, 0, 1),
            ((0, 0, 0), 1, 1, 0),
            ((10, 0, 0), 1, 0, 0),
        ]:
            with self.subTest(position=position, phase=phase, rain=rain, roof=roof):
                actual = field.sample(position, moon_phase=phase, rain=rain, roof=roof)
                self.assertEqual(actual["moonlight"], 0)

    def test_configuration_round_trips_as_independent_json_data(self):
        config = {
            "base_spirit": .2,
            "sources": [source("ghost", [5, 0, 0], radius=8, strength=.5)],
            "barriers": [{"center": [5, 0, 0], "half": [4, 6, 8], "attenuation": .25}],
        }
        expected = json.loads(json.dumps(config))
        field = CultivationField.from_dict(config)
        config["sources"][0]["position"][0] = 500

        encoded = field.to_dict()
        self.assertEqual(encoded, expected)
        restored = CultivationField.from_dict(json.loads(json.dumps(encoded)))
        encoded["barriers"][0]["half"][0] = 1

        self.assertEqual(field.to_dict(), expected)
        self.assertEqual(restored.to_dict(), expected)
        self.assertEqual(CultivationField.from_dict({}).to_dict(), {
            "base_spirit": .1, "sources": [], "barriers": [],
        })
        position = (7, 0, 0)
        self.assertEqual(
            field.sample(position, moon_phase=1, rain=0, roof=0),
            restored.sample(position, moon_phase=1, rain=0, roof=0),
        )

    def test_configuration_rejects_malformed_values_and_unknown_fields(self):
        emitter = source("spirit", [0, 0, 0])
        barrier = {"center": [0, 0, 0], "half": [8, 4, 2], "attenuation": .5}
        for config in [
            None, [],
            {"unknown": 0},
            {"base_spirit": True}, {"base_spirit": "0.2"}, {"base_spirit": float("nan")},
            {"base_spirit": -.1}, {"base_spirit": 1.1},
            {"sources": {}}, {"sources": ()}, {"sources": [None]}, {"sources": [{"kind": "spirit"}]},
            {"sources": [{**emitter, "unknown": 0}]}, {"sources": [{**emitter, "kind": "moonlight"}]},
            {"sources": [{**emitter, "kind": []}]},
            {"sources": [{**emitter, "position": [0, 0]}]},
            {"sources": [{**emitter, "position": (0, 0, 0)}]},
            {"sources": [{**emitter, "position": [0, 0, True]}]},
            {"sources": [{**emitter, "radius": 0}]}, {"sources": [{**emitter, "radius": -1}]},
            {"sources": [{**emitter, "radius": float("inf")}]},
            {"sources": [{**emitter, "radius": 10**400}]},
            {"sources": [{**emitter, "strength": 1.1}]},
            {"barriers": "barrier"}, {"barriers": [{"center": [0, 0, 0]}]},
            {"barriers": [{**barrier, "unknown": 0}]},
            {"barriers": [{**barrier, "center": [0, 0, float("nan")]}]},
            {"barriers": [{**barrier, "half": [8, 4, 0]}]},
            {"barriers": [{**barrier, "half": [8, -4, 2]}]},
            {"barriers": [{**barrier, "attenuation": -.1}]},
            {"barriers": [{**barrier, "attenuation": "0.5"}]},
        ]:
            with self.subTest(config=config), self.assertRaises(ValueError):
                CultivationField.from_dict(config)

    def test_sampling_rejects_malformed_position_and_weather(self):
        field = CultivationField.from_dict({})
        defaults = {"position": (0, 0, 0), "moon_phase": 1, "rain": 0, "roof": 0}
        for options in [
            {"position": (0, 0)}, {"position": (0, float("nan"), 0)},
            {"moon_phase": -.1}, {"moon_phase": float("inf")},
            {"rain": True}, {"rain": float("nan")},
            {"roof": 1.1}, {"roof": "1"},
        ]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                field.sample(**{**defaults, **options})
