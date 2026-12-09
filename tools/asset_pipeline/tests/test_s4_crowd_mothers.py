import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest

from tools.asset_pipeline import s4_crowd_mothers as mothers
from tools.asset_pipeline.s4_crowd_catalog import RECIPES


LEVELS = ("LOD0", "LOD1", "LOD2")


def create_source_fixture(crowd_root):
    visual_pilot = crowd_root / "visual-pilot"
    male_root = visual_pilot / "male-base/local-material-v4/rig"
    female_root = visual_pilot / "realistic-crowd-pilot/hem-fall-repair"
    male_root.mkdir(parents=True)
    female_root.mkdir(parents=True)
    receipts = {"male": [], "female": []}

    for mother, source_root in (("male", male_root), ("female", female_root)):
        for index, lod in enumerate(LEVELS):
            contents = f"{mother}-{lod}".encode("utf-8")
            (source_root / f"{lod}.glb").write_bytes(contents)
            entry = {"asset": lod, "triangles": 3000 - index * 1000}
            if mother == "male":
                entry["sourceSha256"] = sha256(contents).hexdigest()
            else:
                entry["sha256"] = sha256(contents).hexdigest()
            receipts[mother].append(entry)

    male_receipt = visual_pilot / "male-base/local-material-v4/unity-validation/inputs.json"
    male_receipt.parent.mkdir(parents=True)
    male_receipt.write_text(json.dumps({"levels": receipts["male"]}), encoding="utf-8")
    female_receipt = visual_pilot / "realistic-crowd-pilot/hem-fall-repair/female-handoff.json"
    female_receipt.write_text(json.dumps(receipts["female"]), encoding="utf-8")
    return receipts


class CrowdMotherMappingTests(unittest.TestCase):
    def test_all_catalog_recipes_map_to_a_hashed_three_lod_mother(self):
        self.assertEqual(len(RECIPES), 120)
        self.assertEqual(Counter(mothers.mother_for_recipe(recipe) for recipe in RECIPES),
                         {"male": 60, "female": 60})

        with tempfile.TemporaryDirectory() as temporary:
            crowd_root = Path(temporary) / "crowd"
            expected = create_source_fixture(crowd_root)
            report = mothers.verify_source_levels(crowd_root)

            self.assertEqual(report["count"], 6)
            for mother in ("male", "female"):
                paths = mothers.source_levels(crowd_root, mother)
                self.assertEqual(len(paths), 3)
                self.assertTrue(all(path.is_absolute() and path.is_file() for path in paths))
                self.assertEqual([path.stem for path in paths], list(LEVELS))
                actual_hashes = [sha256(path.read_bytes()).hexdigest() for path in paths]
                receipt_key = "sourceSha256" if mother == "male" else "sha256"
                self.assertEqual(actual_hashes,
                                 [row[receipt_key] for row in expected[mother]])

    def test_appearance_parameters_follow_recipe_without_mutating_it(self):
        recipe = next(row for row in RECIPES if row.key == "man-broad-xinggong-square-2")
        original = (recipe.profile, recipe.faction, recipe.face, recipe.hair,
                    recipe.accessory, recipe.trim)

        appearance = mothers.appearance_for_recipe(recipe)

        self.assertEqual(appearance["profile"], recipe.profile)
        self.assertEqual(appearance["faction"], recipe.faction)
        self.assertEqual(appearance["face"], recipe.face)
        self.assertEqual(appearance["hair"], recipe.hair)
        self.assertEqual(appearance["accessory"], recipe.accessory)
        self.assertEqual(appearance["trim"], recipe.trim)
        self.assertEqual((recipe.profile, recipe.faction, recipe.face, recipe.hair,
                          recipe.accessory, recipe.trim), original)

    def test_source_verification_rejects_missing_lod(self):
        with tempfile.TemporaryDirectory() as temporary:
            crowd_root = Path(temporary) / "crowd"
            create_source_fixture(crowd_root)
            (crowd_root / "visual-pilot/male-base/local-material-v4/rig/LOD1.glb").unlink()

            with self.assertRaisesRegex(ValueError, "LOD1"):
                mothers.verify_source_levels(crowd_root)

    def test_source_verification_rejects_duplicate_receipt_lod(self):
        with tempfile.TemporaryDirectory() as temporary:
            crowd_root = Path(temporary) / "crowd"
            create_source_fixture(crowd_root)
            receipt = crowd_root / "visual-pilot/realistic-crowd-pilot/hem-fall-repair/female-handoff.json"
            rows = json.loads(receipt.read_text(encoding="utf-8"))
            rows[-1]["asset"] = "LOD1"
            receipt.write_text(json.dumps(rows), encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "重复"):
                mothers.verify_source_levels(crowd_root)

    def test_source_verification_rejects_changed_source_hash(self):
        with tempfile.TemporaryDirectory() as temporary:
            crowd_root = Path(temporary) / "crowd"
            create_source_fixture(crowd_root)
            receipt = crowd_root / "visual-pilot/male-base/local-material-v4/unity-validation/inputs.json"
            data = json.loads(receipt.read_text(encoding="utf-8"))
            data["levels"][1]["sourceSha256"] = "0" * 64
            receipt.write_text(json.dumps(data), encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "指纹不符"):
                mothers.verify_source_levels(crowd_root)


if __name__ == "__main__":
    unittest.main()
