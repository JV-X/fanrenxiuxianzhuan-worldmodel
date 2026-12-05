from dataclasses import replace
from math import isfinite, sqrt
from threading import Event, get_ident
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from worldmodel.chunks import manager
from worldmodel.schema.units import chunk_at
from worldmodel.schema.world_state import WorldKey


class PreloadTests(unittest.TestCase):
    def test_recent_terrain_is_reused_when_returning_from_another_window(self):
        generated = []

        def recording_generator(key, coord):
            generated.append(coord)
            return manager.generate_chunk(key, coord)

        with manager.ChunkManager(WorldKey(101), workers=1, generator=recording_generator,
                                  retained_chunks=49) as chunks:
            origin = (64., 60., 64.)
            original = chunks.visit(origin, ready_radius=2)
            chunks.wait_for_preload(timeout=5)
            chunks.visit((704., 60., 64.), ready_radius=2)
            chunks.wait_for_preload(timeout=5)
            self.assertFalse(chunks.collision_ready(origin[0], origin[2]))
            self.assertIsNone(chunks.ground_height(origin[0], origin[2]))
            returned = chunks.visit(origin, ready_radius=2)
            self.assertIs(returned, original)
            self.assertEqual(generated.count((0, 0)), 1)

            for distant in (1600., 2624.):
                chunks.visit((distant, 60., 64.), ready_radius=2)
                chunks.wait_for_preload(timeout=5)
            chunks.visit(origin, ready_radius=2)
            self.assertEqual(generated.count((0, 0)), 2)

    def test_prepared_candidate_terrain_owns_immutable_array_data(self):
        writable = None

        def candidate_generator(key, coord):
            nonlocal writable
            terrain = manager.generate_chunk(key, coord)
            writable = terrain.height.copy()
            return replace(terrain, height=writable)

        prepared = manager.prepare_chunk(WorldKey(101), (0, 0), generator=candidate_generator)
        original = prepared.collider.height_at(64., 64.)
        writable[:] = 0.
        self.assertEqual(prepared.collider.height_at(64., 64.), original)
        self.assertFalse(prepared.terrain.height.flags.writeable)

    def test_radius_follows_measured_generation_time(self):
        self.assertEqual(manager.preload_radius(0), 2)
        self.assertEqual(manager.preload_radius(2.0), 2)
        self.assertEqual(manager.preload_radius(2.5), 3)
        self.assertEqual(manager.preload_radius(7.0), 5)

    def test_background_worker_prepares_future_collision_without_blocking_visit(self):
        started, release = Event(), Event()
        caller = get_ident()
        prepare_chunk = manager.prepare_chunk

        def slow_generation(world, coord):
            if get_ident() != caller:
                started.set()
                if not release.wait(5):
                    raise TimeoutError("test did not release preload workers")
            return prepare_chunk(world, coord)

        with patch.object(manager, "prepare_chunk", side_effect=slow_generation):
            with manager.ChunkManager(WorldKey(911)) as chunks:
                try:
                    chunks.visit((64, 60, 64))
                    self.assertTrue(started.wait(2))
                    self.assertTrue(chunks.collision_ready(64, 64))
                    self.assertFalse(chunks.collision_ready(192, 64))
                    self.assertIsNone(chunks.ground_height(192, 64))
                finally:
                    release.set()
                chunks.wait_for_preload(timeout=5)
                landed = chunks.get_loaded((1, 0))
                self.assertIsNotNone(landed)
                self.assertTrue(isfinite(chunks.ground_height(192, 64)))
                self.assertIs(chunks.visit((192, 60, 64)), landed)

    def test_current_collision_survives_unload_and_old_windows_are_evicted(self):
        with manager.ChunkManager(WorldKey(101), p99_seconds=2.5) as chunks:
            original = chunks.visit((64, 60, 64))
            chunks.unload(original.coord)
            self.assertIs(chunks.current_chunk, original)
            self.assertTrue(chunks.collision_ready(64, 64))
            for x in (16384, -16384, 32768, -32768):
                chunks.visit((x, 60, 64))
                self.assertLessEqual(len(chunks.loaded_coords), 49)
            chunks.wait_for_preload(timeout=5)
            self.assertEqual(len(chunks.loaded_coords), 49)
            self.assertEqual(len(chunks.active_coords), 25)
            self.assertNotIn(original.coord, chunks.loaded_coords)
            self.assertIsNone(chunks.ground_height(64, 64))

    def test_background_failure_can_be_retried_without_losing_current_ground(self):
        prepare_chunk = manager.prepare_chunk
        caller = get_ident()

        def fail_background(world, coord):
            if coord == (1, 0) and get_ident() != caller:
                raise OSError("test generation failure")
            return prepare_chunk(world, coord)

        with patch.object(manager, "prepare_chunk", side_effect=fail_background):
            with manager.ChunkManager(WorldKey(909)) as chunks:
                original = chunks.visit((64, 60, 64))
                with self.assertRaises(RuntimeError) as failure:
                    chunks.wait_for_preload(timeout=5)
                self.assertIsInstance(failure.exception.__cause__, OSError)
                self.assertIs(chunks.current_chunk, original)
                self.assertTrue(chunks.collision_ready(64, 64))
                self.assertIsNone(chunks.ground_height(192, 64))
                repaired = chunks.visit((192, 60, 64))
                self.assertEqual(repaired.coord, (1, 0))
                chunks.wait_for_preload(timeout=5)

    def test_r01_02_continuous_flight_crosses_ten_new_chunks_then_reverses_and_lands(self):
        world = WorldKey(208)
        p99 = manager.measure_chunk_p99(world, ((1000 + i, -7 + i % 7) for i in range(100)))
        self.assertGreater(p99, 0)
        with manager.ChunkManager(world, p99_seconds=p99) as chunks:
            flight_height = 115.0
            x, y, z = 64.0, flight_height, -64.0
            chunks.visit((x, y, z))
            chunks.wait_for_preload(timeout=5)
            start = monotonic()
            forward_distance = 10 * 128
            forward_steps = round(forward_distance * 24 / 55)
            descent_speed = 35
            reverse_speed = sqrt(55**2 - descent_speed**2)
            visited = {chunk_at(x, z)}
            landed = False
            for step in range(1, forward_steps + 97):
                sleep(max(0, start + step / 24 - monotonic()))
                forward = step <= forward_steps
                x += (55 if forward else -reverse_speed) / 24
                proposed_y = y if forward else y - descent_speed / 24
                ground = chunks.ground_height(x, z)
                self.assertIsNotNone(ground, f"第 {step} 步脚下碰撞未就绪，区块 {chunk_at(x, z)}")
                y = max(proposed_y, ground)
                chunks.visit((x, y, z))
                if forward:
                    visited.add(chunk_at(x, z))
                    self.assertEqual(y, flight_height)
                elif proposed_y <= ground:
                    self.assertEqual(y, ground)
                    landed = True
                    break
            self.assertEqual(visited, {(cx, -1) for cx in range(11)})
            self.assertLess(chunk_at(x, z)[0], 10)
            self.assertTrue(landed)


if __name__ == "__main__":
    unittest.main()
