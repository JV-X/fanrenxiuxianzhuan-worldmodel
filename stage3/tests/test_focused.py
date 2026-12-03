import math
import unittest
from collections import Counter, defaultdict
from itertools import product

from stage2.layouts import DIRECTIONS, REGION_NAMES, validate_layout
from stage3.data import CONDITION_SIZE, SHAPES, Sample, encode_conditions, encode_world, supplemental_samples
from stage3.focused import focus_group, focused_samples


class FocusedSamplesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.train = list(focused_samples(96, 20261203, split="train"))
        cls.dev = list(focused_samples(8, 20261203, split="dev"))

    def test_reference_layouts_are_accepted_and_encodable(self):
        for row in (*self.train, *self.dev):
            with self.subTest(family=row.world["layout_family"]):
                self.assertIsInstance(row, Sample)
                self.assertEqual(validate_layout(row.world, row.conditions), [])
                self.assertEqual(encode_conditions(row.conditions).shape, (CONDITION_SIZE,))
                self.assertEqual({name: values.shape for name, values in encode_world(row.world).items()}, SHAPES)

    def test_groups_cross_each_spawn_region_and_ridge_side(self):
        groups = {
            "bank_same", "bank_opposite", "ridge_front", "ridge_behind", "together", "apart",
            "entering_valley", "away_from_valley",
        }
        pairs = defaultdict(Counter)
        stream_directions = defaultdict(set)
        for row in self.train:
            conditions = row.conditions
            group = focus_group(conditions)
            spawn = conditions["spawn_region"]
            pairs[group][spawn, conditions["ridge_side"]] += 1
            stream_directions[spawn].add(conditions["stream_direction"])
        self.assertEqual(set(pairs), groups)
        self.assertEqual(Counter(focus_group(row.conditions) for row in self.dev), dict.fromkeys(groups, 1))
        for group, combinations in pairs.items():
            with self.subTest(group=group):
                self.assertEqual(combinations, dict.fromkeys(product(REGION_NAMES, DIRECTIONS), 1))
        for directions in stream_directions.values():
            self.assertEqual(directions, set(DIRECTIONS))

    def test_specified_motion_points_toward_or_away_from_valley_at_requested_speed(self):
        speeds = defaultdict(set)
        for row in self.train:
            conditions = row.conditions
            if "entering_valley" not in conditions:
                continue
            player = row.world["entities"]["han-li"]
            position, velocity = player["position"], player["velocity"]
            valley = row.world["regions"]["pine_valley"]["center"]
            dx, dz = valley[0] - position[0], valley[2] - position[2]
            speed = conditions["spawn_speed"]
            entering = conditions["entering_valley"]
            self.assertAlmostEqual(math.hypot(*velocity), speed)
            sign = 1 if entering else -1
            self.assertAlmostEqual(dx * velocity[0] + dz * velocity[2], sign * math.hypot(dx, dz) * speed)
            speeds[entering].add(speed)
        self.assertEqual(set(speeds), {False, True})
        self.assertTrue(all(len(values) >= 8 for values in speeds.values()))

    def test_rain_has_global_and_regional_strengths_and_dry_rain_history_varies(self):
        scope_widths, strengths = set(), set()
        history = defaultdict(set)
        for row in self.train:
            conditions = row.conditions
            rain = conditions["rain"]
            scope_widths.add(len(rain) if isinstance(rain, dict) else 0)
            rain_by_region = rain if isinstance(rain, dict) else dict.fromkeys(REGION_NAMES, rain)
            for region, strength in rain_by_region.items():
                strengths.add(strength)
                if strength == 0:
                    history[conditions["spawn_region"]].add(conditions["recent_rain"][region])
        self.assertEqual(scope_widths, {0, 1, 2, 3})
        self.assertGreater(len(strengths), 20)
        self.assertGreaterEqual(max(strengths), 0.9)
        self.assertEqual(history, dict.fromkeys(REGION_NAMES, {False, True}))

    def test_identity_ranges_are_disjoint_and_reproducible(self):
        self.assertEqual(list(focused_samples(2, 20261203, split="train")), self.train[:2])
        sources = [self.train, self.dev]
        sources.extend(list(supplemental_samples(2, 20261203, split=split)) for split in ("train", "dev"))
        for field in ("seed", "layout_family"):
            identities = [row.world[field] for source in sources for row in source]
            self.assertEqual(len(identities), len(set(identities)))
        self.assertTrue(all(1 << 62 <= row.world["seed"] < 1 << 63 for row in (*self.train, *self.dev)))
