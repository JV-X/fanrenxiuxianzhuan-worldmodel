import unittest
from collections import Counter

from tools.asset_pipeline.s4_crowd_catalog import RECIPES, PROFILES, FACTIONS


class CrowdCatalogTests(unittest.TestCase):
    def test_catalog_has_120_distinct_locally_assemblable_clothes_faces_and_bodies(self):
        self.assertEqual(len(RECIPES), 120)
        self.assertEqual(len({recipe.key for recipe in RECIPES}), 120)
        outfits = {(row.profile, row.faction, row.face, row.hair, row.accessory, row.trim)
                   for row in RECIPES}
        self.assertEqual(len(outfits), 120)
        self.assertEqual(Counter(item.body_type for item in PROFILES.values()), {"男": 2, "女": 2})
        self.assertEqual({row.faction for row in RECIPES}, set(FACTIONS))
        self.assertEqual({row.hair for row in RECIPES}, {"topknot", "crown", "pony"})
        self.assertEqual({row.accessory for row in RECIPES}, {"satchel", "talisman", "beads"})
