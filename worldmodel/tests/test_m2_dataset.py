import gzip
from hashlib import sha256
import json
from math import hypot
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from worldmodel.chunks.m2_geography import M2_BIOMES, geography_at
from worldmodel.chunks.macro_map import coordinate_value, macro_climate
from worldmodel.exams import m2_grader
from worldmodel.schema.world_state import WorldKey


class M2DatasetTests(unittest.TestCase):
    def setUp(self):
        from worldmodel.ml import m2_dataset

        self.dataset = m2_dataset
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)

    def export(self, **kwargs):
        return self.dataset.export_m2_dataset(self.root / "m2", **kwargs)

    def copy_draft_exam(self):
        exam = self.root / "manifest.json"
        exam.write_bytes(m2_grader.MANIFEST_PATH.read_bytes())
        return exam

    def rewrite_manifest(self, path, change):
        manifest = json.loads(path.read_bytes())
        change(manifest)
        path.write_text(json.dumps(manifest), encoding="utf-8")

    def test_preview_replays_geography_and_exposes_only_numeric_learning_frames(self):
        path = self.export(count=3, start=7, shard_size=2)
        report = self.dataset.audit_m2_dataset(path.parent)
        self.assertEqual(report["scope"], "development-preview")
        self.assertFalse(report["production_ready"])
        self.assertEqual(report["samples"], 6)
        self.assertEqual(report["seed_overlaps"], 0)
        self.assertEqual(report["layout_family_overlaps"], 0)
        self.assertEqual(report["reference_configuration_overlaps"], 0)

        rows = list(self.dataset.read_m2_dataset(path))
        for row in rows:
            key = WorldKey(row["seed"])
            for frame, position in zip(row["frames"], row["configuration"]["positions"], strict=True):
                self.assertEqual(frame["features"][:3], position)
                truth = geography_at(key, position)
                np.testing.assert_allclose(
                    frame["targets"],
                    [truth["biome_weights"][biome] for biome in M2_BIOMES]
                    + [truth["spirit_background"], truth["spirit_vein"], truth["spirit_eye"]],
                )

        train = self.dataset.load_m2_split(path, "training", "G")
        dev = self.dataset.load_m2_split(path, "development", "G")
        self.assertEqual(train.features.shape, (report["frames"] // 2, len(train.feature_names)))
        self.assertEqual(dev.targets.shape, (len(train.features), 11))
        self.assertEqual(train.feature_names[:9], (
            "x_m", "y_m", "z_m", "elevation_m", "temperature_c", "humidity", "woodland", "meadow", "rockland",
        ))
        self.assertEqual(train.target_names[-3:], ("spirit_background", "spirit_vein", "spirit_eye"))

    def test_matter_samples_observe_real_ambient_changes_and_group_simultaneous_contacts(self):
        from worldmodel.ml import m2_matter_candidate as original

        path = self.export(count=1, start=83, clusters=("C",))
        rows = list(self.dataset.read_m2_dataset(path))
        for row in rows:
            frames = row["frames"]
            indices = {name: original.C_FEATURES.index(name)
                       for name in ("task_contact", "contact_light", "contact_rain")}
            contacts = [frame for frame in frames if frame["features"][indices["task_contact"]]]
            self.assertGreater(len({frame["features"][indices["contact_light"]] for frame in contacts}), 12)
            self.assertTrue(any(left["tick"] == right["tick"] for left, right in zip(contacts, contacts[1:])))
            self.assertTrue(any(frame["features"][indices["contact_rain"]] > .05 for frame in contacts))

    def test_known_prior_geometry_fingerprint_still_requires_reference_replay(self):
        path = self.export(count=1, start=83, clusters=("C",))
        self.rewrite_manifest(path, lambda data: data["sources"].update({
            "ml/m2_dataset.py": "e7fb486cc9e423f6d46b1084a811fbe890cff6825b7ffe22f154dadfaebf53f3",
            "schema/world_state.py": "711dd26ac891bb61193386792f138ec95a7069b01987ecfcf14f997f026b56b3",
            "sim/geometry.py": "f99fa203b0e6c2d5085f9ff168ba97222d4515f87c6a9ac621e2e7daf17fa732",
            "sim/stage_c_water.py": "3fc6c778c9f179da36cc3867a29567f3a0d969ccf4fe57d4cfce1a50cf043879",
        }))
        self.assertEqual(self.dataset.audit_m2_dataset(path)["samples"], 2)
        self.rewrite_manifest(path, lambda data: data["sources"].update({"sim/geometry.py": "1" * 64}))
        with self.assertRaisesRegex(ValueError, "参考来源"):
            self.dataset.audit_m2_dataset(path)

    def test_pre_landing_physics_sources_require_exact_frame_replay(self):
        path = self.export(count=1, start=83, clusters=("B",))
        self.rewrite_manifest(path, lambda data: data["sources"].update({
            "ml/m2_dataset.py": "89ae0a566c586ebb0432e75820b9da99ca9c5a3ddeb595f012af51e85f623f0e",
            "schema/world_state.py": "fd2085b5671f748d07000b642410469aa356f2a3012992dd3e0a7c82d4c251aa",
            "sim/m2_motion.py": "4047896b9d0bfece8f172363955e2e981bc7db0795185b8453bfa84b72a47abc",
            "sim/stage_b_physics.py": "628c74ca887f5d13fff39503ea1eecf13483d5134837bda0774b7527074ba306",
        }))
        self.assertEqual(self.dataset.audit_m2_dataset(path)["samples"], 2)
        shard = json.loads(path.read_bytes())["shards"][-1]
        data_file = path.parent / shard["file"]
        row = json.loads(gzip.decompress(data_file.read_bytes()))
        row["frames"][-1]["targets"][-1] += 1.
        data_file.write_bytes(gzip.compress((json.dumps(row) + "\n").encode(), mtime=0))
        digest = sha256(data_file.read_bytes()).hexdigest()
        self.rewrite_manifest(path, lambda data: data["shards"][-1].update(sha256=digest))
        with self.assertRaisesRegex(ValueError, "参考真值"):
            self.dataset.audit_m2_dataset(path)

    def test_g_inputs_expose_raw_anchors_and_geometry_without_teacher_fields(self):
        path = self.export()
        names = self.dataset.load_m2_split(path, "training", "G").feature_names
        key = WorldKey(982)
        position = [1216., 85., 256.]
        actual = self.dataset._geography_frames(key, {"positions": [position]})[0]
        values = dict(zip(names, actual["features"], strict=True))
        self.assertIn("biome_cell_x", values)
        climate = macro_climate(key, position[0], position[2])
        self.assertEqual(tuple(values[name] for name in ("woodland", "meadow", "rockland")), climate.biome_weights)
        self.assertAlmostEqual(values["biome_cell_x"], .1875)
        self.assertAlmostEqual(values["biome_cell_z"], .25)
        for corner, (ix, iz) in {"sw": (1, 0), "se": (2, 0), "nw": (1, 1), "ne": (2, 1)}.items():
            selected = coordinate_value(key, "m2-biome", ix, iz) % 8
            self.assertEqual([values[f"anchor_{corner}_{biome}"] for biome in M2_BIOMES],
                             [float(index == selected) for index in range(8)])
        self.assertEqual(values["landmark_yellow-maple-terrace_dx_m"], 0.)
        self.assertEqual(values["landmark_yellow-maple-terrace_half_x_m"], 62.)
        self.assertEqual(values["spirit_eye_0_dy_m"], 40.)
        self.assertEqual(values["spirit_eye_0_radius_m"], 52.)
        self.assertEqual(values["spirit_eye_0_strength"], .88)
        self.assertLess(actual["targets"][-1], values["spirit_eye_0_strength"])
        self.assertTrue(set(names).isdisjoint((*M2_BIOMES, "spirit_background", "spirit_vein", "spirit_eye")))
        with (patch("worldmodel.chunks.m2_geography._world_biome_weights", side_effect=AssertionError),
              patch("worldmodel.schema.cultivation_field.CultivationField.sample", side_effect=AssertionError),
              patch.object(self.dataset, "geography_at", return_value={
                  "biome_weights": dict.fromkeys(M2_BIOMES, 0.), "spirit_background": 0.,
                  "spirit_vein": 0., "spirit_eye": 0.,
              })):
            alternate = self.dataset._geography_frames(key, {"positions": [position]})[0]
        self.assertEqual(alternate["features"], actual["features"])
        self.assertNotEqual(alternate["targets"], actual["targets"])

    def test_g_preview_contains_unseen_wild_anchors_seams_and_near_far_sources(self):
        path = self.export(count=3, start=7)
        names = self.dataset.load_m2_split(path, "training", "G").feature_names
        wild_anchors = {"training": set(), "development": set()}
        for row in self.dataset.read_m2_dataset(path):
            probes = [(dict(zip(names, frame["features"], strict=True)), frame["targets"])
                      for frame in row["frames"]]
            wild = [features for features, _ in probes if abs(features["x_m"]) > 10_000]
            for axis in ("x", "z"):
                values = {features[f"biome_cell_{axis}"] for features in wild}
                self.assertIn(0., values)
                self.assertIn(1. - 4 / 1024, values)
                self.assertIn(4 / 1024, values)
            wild_anchors[row["split"]].update(
                tuple(features[f"anchor_{corner}_{biome}"] for corner in ("sw", "se", "nw", "ne")
                      for biome in M2_BIOMES) for features in wild
            )
            for source in range(3):
                prefix = f"spirit_eye_{source}"
                nearby = [(features, targets) for features, targets in probes
                          if hypot(*(features[f"{prefix}_d{axis}_m"] for axis in "xyz")) < 600.]
                self.assertTrue(any(targets[-1] > .25 for _, targets in nearby))
                self.assertTrue(any(targets[-1] == 0. and targets[-2] > 0. for _, targets in nearby))
                self.assertTrue(any(targets[-2] == 0. for _, targets in nearby))
                self.assertTrue(any(features[f"{prefix}_dy_m"] > 30. and targets[-1] > 0.
                                    for features, targets in nearby))
        self.assertGreaterEqual(len(wild_anchors["training"]), 6)
        self.assertGreaterEqual(len(wild_anchors["development"] - wild_anchors["training"]), 6)

    def test_atmosphere_slice_moves_two_channels_under_separate_wind_and_rain_layouts(self):
        path = self.export(count=2, clusters=("A",))
        report = self.dataset.audit_m2_dataset(path)
        self.assertEqual(report["frames_by_split_and_cluster"], {"training": {"A": 12}, "development": {"A": 12}})
        for row in self.dataset.read_m2_dataset(path):
            self.assertEqual([frame["tick"] for frame in row["frames"]], list(range(1, 7)))
            first, second, *remaining = row["frames"]
            self.assertEqual(first["features"][-4:], [0., 0., 0., 0.])
            self.assertEqual(second["features"][-4:], first["targets"])
            self.assertTrue(all(0 < amount < 1 for amount in first["targets"]))
            self.assertGreater(remaining[-1]["targets"][1], first["targets"][1])
            wind_x, wind_z, _, downwind_rain, miasma, ghost = first["features"][:6]
            moved_fraction = hypot(wind_x, wind_z) / (24 * 8)
            self.assertAlmostEqual(first["targets"][1],
                                   miasma * moved_fraction * (1 - (.045 + .46 * downwind_rain) / 24))
            self.assertAlmostEqual(first["targets"][3],
                                   ghost * moved_fraction * (1 - (.025 + .18 * downwind_rain) / 24))
            source, receiver = row["configuration"]["positions"]
            if row["split"] == "training":
                self.assertEqual((receiver[0] - source[0], receiver[2] - source[2]), (8., 0.))
            else:
                self.assertEqual((receiver[0] - source[0], receiver[2] - source[2]), (0., -8.))
        train = self.dataset.load_m2_split(path, "training", "A")
        self.assertEqual(train.features.shape, (12, 10))
        self.assertEqual(train.target_names, ("source_miasma", "downwind_miasma", "source_ghost", "downwind_ghost"))
        with self.assertRaisesRegex(ValueError, "没有"):
            self.dataset.load_m2_split(path, "training", "G")

    def test_repeated_export_matches_byte_for_byte(self):
        path = self.export()
        other = self.dataset.export_m2_dataset(self.root / "repeat")
        self.assertEqual(path.read_bytes(), other.read_bytes())
        for shard in json.loads(path.read_bytes())["shards"]:
            name = shard["file"]
            self.assertEqual((path.parent / name).read_bytes(), (other.parent / name).read_bytes())

    def test_reader_checks_every_shard_before_returning_samples(self):
        path = self.export()
        shard = json.loads(path.read_bytes())["shards"][-1]
        with (path.parent / shard["file"]).open("ab") as stream:
            stream.write(b"tamper")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.dataset.load_m2_split(path, "training", "G")

    def test_rehashing_the_shard_cannot_pass_fabricated_teacher_output(self):
        path = self.export()
        manifest = json.loads(path.read_bytes())
        shard = manifest["shards"][0]
        target_path = path.parent / shard["file"]
        row = json.loads(gzip.decompress(target_path.read_bytes()))
        row["frames"][0]["targets"][-1] = 0.2
        edited = gzip.compress((json.dumps(row) + "\n").encode(), mtime=0)
        target_path.write_bytes(edited)
        self.rewrite_manifest(path, lambda value: value["shards"][0].update(sha256=sha256(edited).hexdigest()))
        with self.assertRaisesRegex(ValueError, "参考真值"):
            self.dataset.audit_m2_dataset(path)

    def test_missing_development_shard_is_rejected(self):
        path = self.export()
        self.rewrite_manifest(path, lambda value: value["shards"].pop())
        with self.assertRaisesRegex(ValueError, "分片"):
            self.dataset.audit_m2_dataset(path)

    def test_preview_and_edited_manifests_cannot_enable_production(self):
        path = self.export()
        with self.assertRaisesRegex(ValueError, "开发预览"):
            self.dataset.load_m2_split(path, "training", "G", require_production=True)
        self.rewrite_manifest(path, lambda value: value.update(scope="production"))
        with patch.object(self.dataset, "M2_EXAM_PATH", self.copy_draft_exam()):
            with self.assertRaisesRegex(ValueError, "冻结"):
                self.dataset.audit_m2_dataset(path)

    def test_production_export_without_the_exam_lock_leaves_no_dataset(self):
        path = self.root / "production"
        with patch.object(self.dataset, "M2_EXAM_PATH", self.copy_draft_exam()):
            with self.assertRaisesRegex(ValueError, "冻结"):
                self.dataset.export_m2_dataset(path, scope="production")
        self.assertFalse(path.exists())

    def test_expanded_previews_have_six_real_supervision_contracts(self):
        path = self.export(expanded=True, clusters=self.dataset.CLUSTERS, start=180_128, count=2)
        report = self.dataset.audit_m2_dataset(path)
        self.assertFalse(report['production_ready'])
        self.assertEqual(tuple(report['schemas']), self.dataset.CLUSTERS)
        for clusters in report['frames_by_split_and_cluster'].values():
            self.assertTrue(all(count > 0 for count in clusters.values()))
        self.assertTrue(all(recipe.production_ready for recipe in self.dataset._recipes(
            self.dataset.CLUSTERS, expanded=True).values()))

    def test_having_a_lock_file_is_insufficient_to_export_production(self):
        exam = self.copy_draft_exam()
        exam.with_suffix(".lock.json").write_text("{}", encoding="utf-8")
        with patch.object(self.dataset, "M2_EXAM_PATH", exam):
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                self.dataset.export_m2_dataset(self.root / "production", scope="production")

    def test_preview_detects_semantic_overlap_with_frozen_numeric_probe(self):
        path = self.export()
        row = next(self.dataset.read_m2_dataset(path))
        current = json.loads(m2_grader.MANIFEST_PATH.read_bytes())
        inputs = current["papers"][0]["cases"][0]["inputs"]
        x, y, z = row["configuration"]["positions"][0]
        # 文本中的微小差异进入特征数组后仍是同一个物理探针。
        inputs["west"].append([x + 1e-10, y, z])
        exam = self.root / "manifest.json"
        exam.write_text(json.dumps(current), encoding="utf-8")
        with patch.object(self.dataset, "M2_EXAM_PATH", exam):
            with self.assertRaisesRegex(ValueError, "配置"):
                self.dataset.export_m2_dataset(self.root / "overlap")

    def test_training_preserves_contiguous_world_steps_without_merging_independent_trajectories(self):
        rows = ([{"tick": 7}, {"tick": 7}, {"tick": 8}],
                [{"tick": 8}, {"tick": 8}, {}, {}, {"tick": 8}])

        def replay(path, require_production, collect):
            for frames in rows:
                collect({"split": "training", "cluster": "A",
                         "frames": [{"features": [1.], "targets": [2.], **frame} for frame in frames]})
            return {"schemas": {"A": {"features": ["before"], "targets": ["after"]}}}

        with patch.object(self.dataset, "_scan", side_effect=replay):
            train = self.dataset.load_m2_split(self.root / "m2", "training", "A")
        np.testing.assert_array_equal(train.route_groups, [0, 0, 1, 2, 2, 3, 4, 5])
        self.assertFalse(train.route_groups.flags.writeable)


if __name__ == "__main__":
    unittest.main()
