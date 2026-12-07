"""验证路线 A 瘦身组合、分级更新调度、屋顶射线优化与阶段 A 原生 NEON 融合核。"""

from pathlib import Path
import unittest

import numpy as np

from worldmodel.ml.model_stage_a import StageAModel
from worldmodel.schema.protocol import Action
from worldmodel.schema.world_state import Entity, Weather, WorldKey, WorldState
from worldmodel.sim.engine import Simulator
from worldmodel.sim.environment_geometry import geometry_for
from worldmodel.sim.geometry import line_blocked


class TieredSchedulingTests(unittest.TestCase):
    def test_scheduled_chunks_covers_near_every_tick_and_outer_ring_every_six_ticks(self):
        world = WorldState(WorldKey(2305843009213694376, 2), flat_ground=10.0)
        world.tiered_active = True
        for cx in range(-2, 3):
            for cz in range(-2, 3):
                world.chunk((cx, cz))
        world.add(Entity("player", "flesh", (64.0, 11.0, 64.0), mass=70.0, kind="player"))
        near = {(cx, cz) for cx in range(-1, 2) for cz in range(-1, 2)}
        outer = set(world.chunks) - near

        outer_hits = {coord: 0 for coord in outer}
        for tick in range(1, 7):
            world.tick = tick
            selected = set(world.scheduled_chunks())
            self.assertTrue(near.issubset(selected))
            self.assertLess(len(selected), len(world.chunks))
            for coord in selected & outer:
                outer_hits[coord] += 1
        self.assertTrue(all(count == 1 for count in outer_hits.values()))

    def test_burning_entity_or_local_weather_escalates_outer_chunk_to_24hz(self):
        world = WorldState(WorldKey(2305843009213694376, 2), flat_ground=10.0)
        world.tiered_active = True
        for cx in range(-2, 3):
            for cz in range(-2, 3):
                world.chunk((cx, cz))
        world.add(Entity("player", "flesh", (64.0, 11.0, 64.0), mass=70.0, kind="player"))
        world.add(Entity("far-fire", "dry_wood", (300.0, 11.0, 300.0), static=True, burning=True, fire_intensity=0.8))
        world.local_weather[(-2, -2)] = Weather(rain=0.5)
        for tick in range(1, 7):
            world.tick = tick
            selected = set(world.scheduled_chunks())
            self.assertIn((2, 2), selected)
            self.assertIn((-2, -2), selected)

    def test_roof_ray_fast_path_matches_line_blocked_exactly(self):
        world = WorldState(WorldKey(2305843009213694376, 2))
        world.chunk((0, 0))
        world.add(Entity("canopy", "rock", (40.0, 48.0, 40.0), mass=800.0, static=True, half=(6.0, 1.0, 6.0)))
        geometry = geometry_for(world)
        geometry.sync(world)
        grid = geometry.grids[(0, 0)]
        offset = (-6.0, 24.0, 4.0)
        hits = geometry._roof_ray(world, grid, offset)
        expected = np.zeros_like(hits)
        expected[0] = True
        eps_y = 4 * offset[1] * 1e-8
        for idx in np.ndindex(hits.shape):
            if idx[0] == 0:
                continue
            x, y, z = grid.points[idx]
            start = (float(x), float(y + eps_y), float(z))
            end = (float(x + offset[0]), float(y + offset[1]), float(z + offset[2]))
            expected[idx] = line_blocked(world, start, end)
        np.testing.assert_array_equal(hits, expected)


class StageAFusedNativeParityTests(unittest.TestCase):
    def test_fused_native_matches_cpu_stage_a_within_tolerance(self):
        ckpt = Path("assets/training/s2/stage-a-r6/stage-a.safetensors")
        dylib = Path("assets/training/s2/stage-a-r6/stage-a-native.dylib")
        if not ckpt.exists() or not dylib.exists():
            self.skipTest("本地 S2 阶段 A 权重或原生库未生成")
        from worldmodel.ml.stage_a_native import NativeWindow

        fused = StageAModel.load(ckpt)
        fused.native = NativeWindow(dylib)
        fused.terrain.native = fused.native
        self.assertTrue(fused.native.supports_fused)

        cpu = StageAModel.load(ckpt)
        cpu.native = None
        cpu.terrain.native = None

        w1 = WorldState(WorldKey(2305843009213694376, 2))
        w2 = WorldState(WorldKey(2305843009213694376, 2))
        for cx in (-1, 0, 1):
            for cz in (-1, 0, 1):
                w1.chunk((cx, cz))
                w2.chunk((cx, cz))
        s1 = Simulator(w1, stages=(fused, *Simulator(w1).stages[1:]))
        s2 = Simulator(w2, stages=(cpu, *Simulator(w2).stages[1:]))
        for tick in range(1, 15):
            actions = [Action(kind="weather", vector=(0.6, 0.0, 0.0)), Action(kind="wind", vector=(0.0, 0.0, 20.0), duration=8)] if tick == 4 else []
            s1.step(actions)
            s2.step(actions)
        for field in ("temp", "rain", "storm", "light", "humidity", "fog", "roof", "wind"):
            for coord in w1.chunks:
                diff = float(np.max(np.abs(getattr(w1.chunks[coord], field) - getattr(w2.chunks[coord], field))))
                self.assertLess(diff, 1e-4, msg=f"{field} at {coord} diff={diff}")


if __name__ == "__main__":
    unittest.main()
