import unittest

import numpy as np

from worldmodel.chunks.generator_ref import generate_chunk
from worldmodel.chunks.m2_geography import (
    LANDMARKS, decorate_m2_generator, geography_at, landmarks_in_chunk, permission_zone_at, spirit_sources_config,
)
from worldmodel.chunks.manager import ChunkManager
from worldmodel.schema.cultivation_field import CultivationField
from worldmodel.schema.units import chunk_at
from worldmodel.schema.world_state import WorldKey


class M2GeographyTests(unittest.TestCase):
    def test_r01_09_eight_biomes_blend_deterministically_in_world_coordinates(self):
        key = WorldKey(412)
        point = (-4096.1, 35., 7168.2)
        result = geography_at(key, point)
        weights = result["biome_weights"]

        assert set(weights) == {
            "pine-valley", "yue-town", "forbidden-swamp", "ancient-battlefield",
            "star-sea", "holy-mountain", "ice-fire-palace", "nether-wastes",
        }
        assert all(0 <= weight <= 1 for weight in weights.values())
        self.assertAlmostEqual(sum(weights.values()), 1.)
        assert result["biome"] == max(weights, key=weights.get)
        assert result == geography_at(key, point)
        assert weights != geography_at(WorldKey(413), point)["biome_weights"]

        left = geography_at(key, (-4096.0001, point[1], point[2]))["biome_weights"]
        right = geography_at(key, (-4095.9999, point[1], point[2]))["biome_weights"]
        np.testing.assert_allclose(tuple(left.values()), tuple(right.values()), atol=1e-6)

    def test_r01_09_m2_chunk_weights_match_across_edges_and_keep_m1_ground(self):
        for version in (1, 2):
            with self.subTest(version=version):
                key = WorldKey(32, version)
                generate_m2 = decorate_m2_generator(generate_chunk)
                west, east, north = (generate_m2(key, coord) for coord in ((-1, -1), (0, -1), (-1, 0)))
                original = generate_chunk(key, (-1, -1))
                assert original.biome_weights.shape == (33, 33, 3)
                assert west.biome_weights.shape == (33, 33, 8)
                assert not west.biome_weights.flags.writeable
                np.testing.assert_allclose(west.biome_weights.sum(axis=-1), 1.)
                np.testing.assert_array_equal(west.biome_weights[:, -1], east.biome_weights[:, 0])
                np.testing.assert_array_equal(west.biome_weights[-1, :], north.biome_weights[0, :])
                np.testing.assert_array_equal(west.height, original.height)
                np.testing.assert_array_equal(west.water_depth, original.water_depth)
                np.testing.assert_array_equal(west.height[:, -1], east.height[:, 0])
                assert west.objects == original.objects

                sample = geography_at(key, (0., 30., -84.))["biome_weights"]
                np.testing.assert_allclose(west.biome_weights[11, -1], tuple(sample.values()))

    def test_r01_09_turning_back_and_reentering_build_the_same_ground_and_biome(self):
        key = WorldKey(97)
        manager = ChunkManager(key, workers=1, generator=decorate_m2_generator(generate_chunk))
        try:
            manager.visit((192., 45., 64.), ready_radius=0)
            east_entry = manager.visit((64., 45., 64.), ready_radius=0)
            height = manager.ground_height(64., 64.)
            assert height is not None
            manager.visit((-1024., 45., 64.), ready_radius=0)
            assert manager.get_loaded((0, 0)) is None
            west_entry = manager.visit((64., 45., 64.), ready_radius=0)
            assert manager.collision_ready(64., 64.)
            assert manager.ground_height(64., 64.) == height
            np.testing.assert_array_equal(east_entry.biome_weights, west_entry.biome_weights)
        finally:
            manager.close()

    def test_r01_10_spirit_eye_and_vein_have_distinct_finite_support(self):
        key = WorldKey(61)
        center = (1216., 45., 256.)
        near_eye = (1232., 45., 256.)
        outside_eye = (1268., 45., 256.)
        away = (-1600., 45., -512.)
        eye, edge, vein, ordinary = (geography_at(key, point) for point in (center, near_eye, outside_eye, away))

        assert 0 < edge["spirit_eye"] < eye["spirit_eye"] <= 1
        assert vein["spirit_eye"] == 0
        assert 0 < vein["spirit_vein"] < eye["spirit_vein"]
        assert eye["spirit_background"] == 1.
        assert ordinary["spirit_eye"] == ordinary["spirit_vein"] == 0.
        assert ordinary["spirit_background"] == .1
        assert eye["spirit_background"] > vein["spirit_background"] > ordinary["spirit_background"]

        field = CultivationField.from_dict({"sources": spirit_sources_config()})
        for position in (center, near_eye, outside_eye, away):
            self.assertAlmostEqual(
                field.sample(position, moon_phase=0., rain=0., roof=0.)["spirit"],
                geography_at(key, position)["spirit_background"],
            )

    def test_r01_12_sea_geometry_and_current_distinguish_water_from_air_and_ground(self):
        key = WorldKey(86)
        x, z = 5504., 1152.
        dry = geography_at(key, (64., -40., 64.))
        above = geography_at(key, (x, 0., z))
        shallow = geography_at(key, (x, -.5, z))
        deep = geography_at(key, (x, -75., z))
        below_bed = geography_at(key, (x, above["seabed_m"] - .5, z))

        assert dry["sea_depth_m"] == 0
        assert dry["sea_surface_m"] is dry["seabed_m"] is None
        assert above["sea_surface_m"] == 0
        self.assertAlmostEqual(above["sea_depth_m"], -above["seabed_m"])
        assert deep["sea_depth_m"] == above["sea_depth_m"] > 75.
        assert not dry["submerged"] and not above["submerged"] and not below_bed["submerged"]
        assert shallow["submerged"] and deep["submerged"]
        assert dry["deep_current_mps"] == above["deep_current_mps"] == below_bed["deep_current_mps"] == (0., 0.)
        assert 0. < np.linalg.norm(shallow["deep_current_mps"]) < np.linalg.norm(deep["deep_current_mps"])

    def test_r01_14_landmark_footprint_is_clipped_and_only_one_chunk_owns_entrance(self):
        market = LANDMARKS["tainan-market"]
        entrance_x, entrance_z = market.entrance_xz
        key = WorldKey(513)
        assert geography_at(key, (entrance_x, 40., entrance_z))["landmarks"][0]["id"] == "tainan-market"
        assert geography_at(WorldKey(1), (entrance_x, 40., entrance_z))["landmarks"][0]["entrance_xz"] == market.entrance_xz

        owners = []
        parts = []
        for cz in (0, 1):
            for cx in (2, 3):
                coord = (cx, cz)
                local, = (part for part in landmarks_in_chunk(coord) if part["id"] == market.id)
                min_x, min_z, max_x, max_z = local["bounds_xz"]
                assert cx * 128 <= min_x < max_x <= (cx + 1) * 128
                assert cz * 128 <= min_z < max_z <= (cz + 1) * 128
                if local["owns_entrance"]:
                    owners.append(coord)
                    assert local["entrance_xz"] == market.entrance_xz
                    assert local["story_ids"] == market.story_ids
                else:
                    assert local["entrance_xz"] is None
                    assert local["story_ids"] == ()
                parts.append(local)

        assert len(parts) == 4
        assert owners == [chunk_at(entrance_x, entrance_z)]
        assert not landmarks_in_chunk((-20, -20))
        story_ids = [story for landmark in LANDMARKS.values() for story in landmark.story_ids]
        assert len(story_ids) == len(set(story_ids))

    def test_r16_permission_zone_is_fixed_and_excludes_its_upper_edge(self):
        key = WorldKey(63)
        assert permission_zone_at((384., 40., 128.)) == "tainan_market"
        assert geography_at(key, (384., 40., 175.999))["permission_zone"] == "tainan_market"
        assert permission_zone_at((384., 40., 176.)) is None
        assert permission_zone_at((6272., 40., 1152.)) == "tianxing_city"
        assert permission_zone_at((6144., 40., 1152.)) == "tianxing_city"
        assert permission_zone_at((6000., 40., 1152.)) is None

    def test_geography_rejects_invalid_world_coordinates(self):
        for position in ((0., 0.), (float("nan"), 0., 0.), (0., 0., 2**54)):
            with self.subTest(position=position), self.assertRaises(ValueError):
                geography_at(WorldKey(14), position)
