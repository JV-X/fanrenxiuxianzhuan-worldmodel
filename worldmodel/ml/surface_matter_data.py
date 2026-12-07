"""为地表候选生成水量、流速、冰层、湿度和水温的参考标签。"""

from dataclasses import dataclass

import numpy as np

from worldmodel.exams.leakage import audit_against_frozen
from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.schema.units import DT, SURFACE_CELL_M
from worldmodel.schema.world_state import WorldKey, WorldState
from worldmodel.sim.stage_c_water import _reference_evolve, _reference_outflow


@dataclass(frozen=True, slots=True)
class SurfaceData:
    flow_inputs: np.ndarray
    flow_targets: np.ndarray
    flow_memory: np.ndarray
    surface_inputs: np.ndarray
    surface_targets: np.ndarray


def _sources(split, pool):
    families = (("terraced-canals", "sunlit-floodplain") if split == "training"
                else ("rocky-rivulets", "sheltered-shallows"))
    return [{"seed": seed_for(pool, 1_300_000 + index), "split": split,
             "layout_family": f"surface-{families[index % len(families)]}"}
            for index in range(12)]


def surface_datasets(fields):
    training = _sources("training", SeedPool.TRAINING)
    development = _sources("development", SeedPool.DEVELOPMENT)
    audit = audit_against_frozen((*training, *development))
    return _generate(training, fields), _generate(development, max(1, fields // 3)), audit


def _generate(sources, fields):
    generated_flow, generated_surface, memory = [], [], []
    for source in sources:
        rng = np.random.default_rng(source["seed"])
        direction = 1 if source["split"] == "training" else -1
        world = WorldState(WorldKey(source["seed"]), flat_ground=0.)
        chunk = world.chunk((direction * 13, direction * 7))
        shape = chunk.water_depth.shape
        for _ in range(fields):
            base = np.where(rng.random(shape) < .5, 0., np.exp(rng.uniform(-8., 1.3, shape)))
            mobile = np.exp(rng.uniform(-10.5, 1.3, shape))
            water = base + mobile
            drop = mobile * np.exp(rng.uniform(-7., 7., shape))
            vectors = rng.choice((-1., 1.), size=(*shape, 2)) * rng.uniform(0., 4., (*shape, 2))
            direction_grid = np.full(shape, 3 if direction > 0 else 2, dtype=np.int8)
            chunk.water_depth[:], chunk.base_water_depth[:] = water, base
            chunk.ice.fill(0.)
            chunk.water_flow[:] = 0.
            flux = _reference_outflow(chunk, mobile, drop, direction_grid)
            flow_speed = np.abs(chunk.water_flow[..., 1]) * DT / SURFACE_CELL_M
            generated_flow.append((
                np.stack((water, mobile, drop), axis=-1).reshape(-1, 3),
                np.stack((flux / mobile, flow_speed), axis=-1).reshape(-1, 2),
            ))
            chunk.water_flow[:] = vectors
            _reference_outflow(chunk, mobile, np.zeros(shape), np.full(shape, -1, dtype=np.int8))
            no_base = base <= 1e-5
            memory.extend((chunk.water_flow[no_base, 0] / vectors[no_base, 0]).tolist())

            base[rng.random(shape) < .4] = 0.
            mobile[rng.random(shape) < .5] = 0.
            depth = base + mobile
            speed = np.where(rng.random(shape) < .65, rng.uniform(0., 1., shape), rng.uniform(0., 12., shape))
            temperature = np.where(rng.random(shape) < .15, rng.uniform(-1., 1., shape),
                                   rng.uniform(-28., 42., shape))
            rain = np.where(rng.random(shape) < .3, 0., rng.uniform(0., 1., shape))
            ice = np.minimum(depth, rng.uniform(0., .1, shape))
            soil = rng.uniform(0., 1., shape)
            water_temp = rng.uniform(-8., 39., shape)
            chunk.base_water_depth[:], chunk.water_depth[:] = base, depth
            chunk.ice[:], chunk.soil_wetness[:], chunk.water_temp[:] = ice, soil, water_temp
            chunk.water_flow[..., 0], chunk.water_flow[..., 1] = speed, 0.
            _reference_evolve(chunk, temperature, rain)
            generated_surface.append((
                np.stack((depth, base, ice, speed, soil, temperature, rain, water_temp), axis=-1).reshape(-1, 8),
                np.stack((depth - chunk.water_depth, chunk.ice - ice, chunk.soil_wetness - soil,
                          chunk.water_temp - water_temp), axis=-1).reshape(-1, 4),
            ))
    return SurfaceData(
        *(np.concatenate(items) for items in zip(*generated_flow, strict=True)), np.array(memory),
        *(np.concatenate(items) for items in zip(*generated_surface, strict=True)),
    )
