"""自参考世界导出可复现的 S1 监督样本。"""

import argparse
import gzip
import json
from collections.abc import Iterator
from dataclasses import fields, is_dataclass
from hashlib import sha256
from itertools import islice
from math import log1p
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from worldmodel.chunks.boundary import coordinate_value, shared_boundary
from worldmodel.chunks.generator_ref import generate_chunk
from worldmodel.chunks.macro_map import macro_climate
from worldmodel.exams.leakage import audit_against_frozen, audit_manifest, check_provenance
from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.protocol import Action, action_from_dict, world_from_dict, world_to_dict
from worldmodel.schema.units import CHUNK_SIZE_M, SURFACE_CELLS, SURFACE_CELL_M, TICK_RATE, chunk_at
from worldmodel.schema.world_state import GENERATOR_VERSION, Entity, WorldKey, WorldState

DATASET_VERSION = 1
REFERENCE_VERSION = 1
SAMPLE_FAMILIES = ("Chunk-G", "Causal-MoE-F", "TimeSkip-T")
PROFILES = ("smoke", "training")
TRAINING_RETURN_SECONDS = (30, 120, 300, 600)
_SPLITS = {SeedPool.TRAINING: "training", SeedPool.DEVELOPMENT: "development"}
_LAYOUTS = {
    SeedPool.TRAINING: {
        "Chunk-G": "chunk-positive-east-bank",
        "Causal-MoE-F": "thermal-stepped-arc",
        "TimeSkip-T": "return-west-embankment",
    },
    SeedPool.DEVELOPMENT: {
        "Chunk-G": "chunk-negative-north-bank",
        "Causal-MoE-F": "thermal-crosswind-corridor",
        "TimeSkip-T": "return-south-canal",
    },
}

_RECIPE_LAYOUTS = {
    'wet_heat': ('drying-hearth-east', 'drying-porch-north'),
    'ice_load': ('ice-shelf-east', 'ice-cove-north'),
    "weather": ("shelf-and-pool", "windward-notched-roof"),
    "wind_smoke": ("western-windbreak", "southern-windbreak-cove"),
    "river_motion": ("east-sloping-river-bench", "north-stepped-ford"),
    "heat_rain": ("east-sheltered-fire-lane", "north-staggered-fire-lane"),
    "frost": ("cold-runoff-hollow", "cold-cut-bank"),
    "quench": ("steel-on-sand", "steel-by-stone-porch"),
    "conductivity": ("forked-metal-pond", "terraced-wood-pond"),
    "return_dry": ("dry-revisit-east-basin", "dry-revisit-north-bay"),
    "return_rain": ("rain-revisit-east-basin", "rain-revisit-north-bay"),
}
_RECIPE_RULES = {
    "weather": ("R02-02", "R02-03", "R02-05", "R02-06", "R02-07", "R02-08", "R10-04"),
    "wind_smoke": ("R02-03", "R02-04", "R03-05", "R06-03", "R06-04", "R10-02", "R10-04"),
    "river_motion": ("R01-04", "R01-05", "R03-04", "R03-06", "R03-07", "R03-09", "R08-03"),
    "heat_rain": ("R05-02", "R05-03", "R05-05", "R06-01", "R06-02", "R10-02", "R10-03"),
    "frost": ("R03-04", "R05-06", "R06-05"),
    "quench": ("R05-02", "R05-03", "R05-07", "R06-02", "R06-05"),
    "conductivity": ("R02-07", "R06-06"),
    "return_dry": ("R05-05", "R06-01", "R11-02", "R11-03"),
    "return_rain": ("R05-05", "R06-02", "R11-02", "R11-03"),
}


def _header(family, pool, key, variant, *, recipe=None):
    layout = _LAYOUTS[pool][family] if recipe is None else _RECIPE_LAYOUTS[recipe][int(pool)]
    return {
        "id": f"{family}/{key.seed}/{layout}/{variant}",
        "family": family,
        "split": _SPLITS[pool],
        "seed": key.seed,
        "layout_family": layout,
        "variant": variant,
        "dataset_version": DATASET_VERSION,
        "generator_version": key.generator_version,
        "reference_version": REFERENCE_VERSION,
    }


def _boundary_sample(key, axis, coord):
    boundary = shared_boundary(key, axis, coord)
    return {
        "key": [axis, *coord],
        "height": boundary.height.tolist(),
        "biome_weights": boundary.biome_weights.tolist(),
        "river": _record(boundary.river) if boundary.river is not None else None,
        "road": _record(boundary.road) if boundary.road is not None else None,
    }


def _chunk_rows(pool, key, index):
    if pool is SeedPool.TRAINING:
        x, z = 32 + index, -16 - index * 2
    else:
        x, z = -64 - index * 2, 24 + index * 4
    for offset, variant in enumerate(("road", "river")):
        coord = x, z + offset
        chunk = generate_chunk(key, coord)
        center_x, center_z = ((axis + 0.5) * CHUNK_SIZE_M for axis in coord)
        yield {
            **_header("Chunk-G", pool, key, variant),
            "input": {
                "coord": list(coord),
                "macro": _record(macro_climate(key, center_x, center_z)),
                "boundaries": {
                    "south": _boundary_sample(key, "x", coord),
                    "north": _boundary_sample(key, "x", (x, z + offset + 1)),
                    "west": _boundary_sample(key, "z", coord),
                    "east": _boundary_sample(key, "z", (x + 1, z + offset)),
                },
            },
            "target": {
                "height": chunk.height.tolist(),
                "water_depth": chunk.water_depth.tolist(),
                "water_flow": chunk.water_flow.tolist(),
                "biome_weights": chunk.biome_weights.tolist(),
                "river_centerline": _json_value(chunk.river_centerline),
                "road_centerline": _json_value(chunk.road_centerline),
                "objects": [_record(value) for value in chunk.objects],
            },
        }


def _json_value(value):
    if isinstance(value, (np.ndarray, np.generic)):
        return value.tolist()
    if is_dataclass(value):
        return _record(value)
    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    return value


def _record(value):
    return {field.name: _json_value(getattr(value, field.name)) for field in fields(value)}


def _snapshot(world, *, region=None, baselines=False):
    data = world_to_dict(world)
    if region is not None:
        data["local_weather"] = [entry for entry in data["local_weather"] if entry[0] == region]
        data["chunks"] = [chunk for chunk in data["chunks"] if chunk["coord"] == region]
        data["entities"] = [
            item for item in data["entities"] if chunk_at(item["pos"][0], item["pos"][2]) == region
        ]
    if baselines:
        for entry in data['chunks']:
            chunk = world.chunks[entry['coord']]
            for field in ('base_height', 'base_water_depth'):
                grid = getattr(chunk, field)
                entry[field] = float(grid.flat[0]) if np.all(grid == grid.flat[0]) else grid.tolist()
    return _json_value(data)


def _thermal_world(key, pool, index, threshold, side):
    world = WorldState(key, flat_ground=0.)
    origin = (3 + index, -2) if pool is SeedPool.TRAINING else (-7 - index, 3)
    x, z = (coord * CHUNK_SIZE_M for coord in origin)
    offset = coordinate_value(key, "thermal-geometry", *origin) % 9
    x, z = x + 45 + offset, z + 42
    chunk = world.chunk(origin)
    if pool is SeedPool.TRAINING:
        material = "dry_wood"
        world.add(Entity("ballast", "rock", (x - 8, 0.5, z + 5), mass=650, static=True))
        world.add(Entity("carrier", "dry_wood", (x + 5, 1., z + 3), mass=18))
        wind = (6., 0., 2.)
    else:
        material = "live_wood"
        world.add(Entity("wall_a", "rock", (x - 7, 2., z), half=(1., 2., 4.), static=True))
        world.add(Entity("wall_b", "rock", (x + 7, 2., z), half=(1., 2., 4.), static=True))
        world.add(Entity("carrier", "metal", (x, 1., z + 7), mass=35))
        chunk.base_humidity = .65
        wind = (0., 0., -9.)
    extinction = threshold == "extinction"
    # 干燥材料的回落线比起燃线低 24℃。正负样本对称取到两侧。
    limit = MATERIALS[material].ignition - (24 if extinction else 0)
    world.add(Entity("ignition_target", material, (x, .5, z), mass=15, static=True,
                     temp=limit + (2 if side == "above" else -2), burning=extinction))
    return world, wind


def _trace_stages(world, interventions, horizon, *, capture=None):
    from worldmodel.sim.engine import DEFAULT_STAGES, Simulator

    stages = []
    recording = False
    baselines = capture is not None

    def trace(phase, step):
        def traced(state, context):
            step(state, context)
            if not recording:
                return
            stages.append({
                "phase": phase,
                "state": _snapshot(state, baselines=baselines),
                "signals": _json_value({
                    "heat": context.heat,
                    "heat_sources": context.heat_sources,
                    "impacts": context.impacts,
                    "immersed": context.immersed,
                    "lightning": context.lightning,
                    "drafts": context.drafts,
                    "incoming_water": context.incoming_water,
                    "terrain_changes": sorted(context.terrain_changes),
                }),
            })
        return traced

    simulator = Simulator(world, stages=tuple(
        trace(phase, step) for phase, step in zip("ABCD", DEFAULT_STAGES, strict=True)
    ))
    for step in range(horizon):
        actions = interventions.get(step, ())
        recording = capture is None or step in capture
        if recording:
            before = _snapshot(world, baselines=baselines)
        events = simulator.step(actions)
        if not recording:
            continue
        records = simulator.records.to_dict()
        yield before, {
            "tick": world.tick,
            "actions": _json_value(actions),
            "stages": stages.copy(),
            "events": _json_value(events),
            "records": _json_value({
                "entity_deltas": records["entity_deltas"],
                "terrain_deltas": records["terrain_deltas"],
                "crossings": records["crossings"],
                "render": simulator.records.render,
            }),
        }
        stages.clear()


def _causal_rows(pool, key, index, *, horizons=(1, 4)):
    for threshold in ("ignition", "extinction"):
        for side in ("below", "above"):
            world, wind = _thermal_world(key, pool, index, threshold, side)
            before = _snapshot(world, baselines=max(horizons) > 4)
            interventions = {
                0: (Action("wind", source="sample_gust", vector=wind, duration=4),),
                1: (Action("push", target="carrier", vector=(3., 0., 1.)),),
            }
            frames = [frame for _, frame in _trace_stages(
                world, interventions, max(horizons),
                capture=set(range(max(horizons))) if max(horizons) > 4 else None,
            )]
            for horizon in horizons:
                yield {
                    **_header("Causal-MoE-F", pool, key, f"{threshold}-{side}-{horizon}"),
                    "threshold": threshold,
                    "threshold_side": side,
                    "horizon_ticks": horizon,
                    "input": before,
                    "frames": frames[:horizon],
                }


def _return_world(key, pool, index):
    world = WorldState(key, flat_ground=0.)
    if pool is SeedPool.TRAINING:
        region = (9 + index, -5)
        x, z = (coord * CHUNK_SIZE_M for coord in region)
        source_pos, target_pos = (x - 2., .5, z + 23.), (x + 2., .5, z + 23.)
        world.add(Entity("bank_rock", "rock", (x + 8., .5, z + 29.), static=True))
    else:
        region = (-13 - index, 8)
        x, z = (coord * CHUNK_SIZE_M for coord in region)
        source_pos, target_pos = (x + 31., .5, z - 2.), (x + 31., .5, z + 2.)
        world.add(Entity("wet_canvas", "cloth", (x + 42., .5, z + 10.), static=True, wetness=.8))
        world.add(Entity("sluice", "metal", (x + 23., .5, z + 9.), static=True))
    world.add(Entity("receiver", "dry_wood", target_pos, mass=12, static=True, temp=85.))
    world.chunk(region)
    return world, region, source_pos


def _timeskip_rows(pool, key, index):
    from worldmodel.sim.engine import Simulator

    for elapsed, fire_after in ((12, None), (24, 9), (48, 40)):
        world, region, source_pos = _return_world(key, pool, index)
        simulator = Simulator(world)
        before = _snapshot(world, region=region)
        simulator.unload(region)
        for step in range(elapsed):
            if step == fire_after:
                # 邻区的真实燃烧经 C/D 自动登记越界热量，供离屏区回放。
                world.add(Entity("neighbor_fire", "dry_wood", source_pos, static=True, temp=380.,
                                 fire_intensity=1., burning=True))
            simulator.step()
        crossings = simulator.records.entering(region, before["tick"], world.tick)
        if fire_after is not None and not crossings:
            raise ValueError("离屏样本的邻区火线未产生真实越界记录")
        simulator.restore(region)
        yield {
            **_header("TimeSkip-T", pool, key, f"{elapsed}-ticks"),
            "elapsed_ticks": elapsed,
            "input": {
                "region": list(region),
                "snapshot": before,
                "crossings": _json_value(crossings),
            },
            "target": _snapshot(world, region=region),
        }


class _RecipeScene:
    def __init__(self, key, pool, index, recipe):
        self.world = WorldState(key, flat_ground=0.)
        self.rotated = pool is SeedPool.DEVELOPMENT
        self.region = (-73 - index, 38) if self.rotated else (51 + index, -47)
        self.chunk = self.world.chunk(self.region)
        self.seed_offset = coordinate_value(key, recipe, *self.region) % 5
        self.chunk.base_humidity = .35 + .04 * self.seed_offset

    def pos(self, x, y, z):
        if self.rotated:
            x, z = CHUNK_SIZE_M - z, x
        return self.region[0] * CHUNK_SIZE_M + x, y, self.region[1] * CHUNK_SIZE_M + z

    def vector(self, x, y, z):
        return (-z, y, x) if self.rotated else (x, y, z)

    def box(self, name, material, position, **options):
        if self.rotated and 'half' in options:
            x, y, z = options['half']
            options['half'] = z, y, x
        entity = Entity(name, material, self.pos(*position), **options)
        self.world.add(entity)
        return entity

    def ground(self, elevation):
        z, x = np.indices(self.chunk.height.shape) * SURFACE_CELL_M
        a, b = (z, CHUNK_SIZE_M - x) if self.rotated else (x, z)
        self.chunk.height[:] = self.chunk.base_height[:] = elevation(a, b)

    def pool(self, position, depth, flow=0., radius=1):
        chunk, row, col = self.world.surface_cell(*self.pos(*position)[::2])
        cells = np.s_[row-radius:row+radius+1, col-radius:col+radius+1]
        chunk.water_depth[cells] = chunk.base_water_depth[cells] = depth
        chunk.water_flow[cells] = self.vector(flow, 0., 0.)[::2]
        return chunk, cells


def _weather_recipe(scene):
    scene.chunk.base_temp = 12. - .4 * scene.seed_offset
    scene.chunk.humidity[:] = .86
    scene.pool((62, 0, 53), 1.4, radius=3)
    scene.box('canopy', 'rock', (39, 5, 53), static=True,
              half=(4 + scene.seed_offset, .6, 5))
    scene.box('dry_board', 'live_wood', (46, 1, 55), static=True)
    scene.box('wet_cloth', 'cloth', (62, 1, 46), wetness=.4, static=True)
    scene.box('thin_spire', 'metal', (96, 9, 50), half=(.6, 9, .6), static=True)
    region = scene.region if scene.rotated else None
    if region is not None:
        scene.world.chunk((region[0] + 1, region[1]))
    return {
        16: (Action('weather', vector=(.60, 0., 0.), region=region),),
        100: (Action('weather', vector=(.95, .9, 0.), region=region, duration=94),),
        196: (Action('weather', vector=(0., 0., 0.), region=region),),
    }, (0, 16, 76, 100, 144, 196, 250)


def _wind_smoke_recipe(scene):
    scene.ground(lambda x, z: np.maximum(0., 8. - .5 * abs(x - 42.)) * (z < 78.))
    scene.box('windbreak', 'rock', (46, 5, 48), half=(1.5, 5., 10.), static=True)
    if scene.rotated:
        scene.box('wing_wall', 'rock', (69, 2, 72), half=(6., 2., 1.), static=True)
    scene.box('smoke_source', 'dry_wood', (58, 1, 48), temp=386., burning=True,
              fire_intensity=.8, fuel=.45, static=True)
    scene.box('wood_chip', 'dry_wood', (78, 1, 44), mass=8.)
    scene.box('stone_ballast', 'rock', (84, 1, 60), mass=800.)
    strength = 17 + scene.seed_offset
    return {
        0: (Action('wind', source='gust', vector=scene.vector(strength, 0., 0.), duration=110),
            Action('wind', source='updraft', vector=scene.vector(0., 1., 4.), duration=31)),
        83: (Action('wind', source='gust', vector=scene.vector(0., 2., strength), duration=75),),
        134: (Action('weather', vector=(.8, 0., 0.), duration=90),),
    }, (0, 56, 83, 112, 134, 186)


def _river_recipe(scene):
    if scene.rotated:
        scene.ground(lambda x, z: np.clip((49. - x) * np.where(z < 49., .82, .42), 0., 12.))
    else:
        scene.ground(lambda x, z: np.clip((49. - x) * .58, 0., 9.))
    scene.pool((68, 0, 60), 2.6 + .2 * scene.seed_offset, 3.1, radius=5)
    scene.box('floating_crate', 'dry_wood', (65, 3.7, 60), mass=22., vel=scene.vector(1., -3., 0.))
    scene.box('sinking_iron', 'metal', (70, 4.4, 71), mass=210., vel=scene.vector(0., -3., 0.))
    scene.box('slope_crate', 'dry_wood', (42, 5.3, 44), mass=30., vel=scene.vector(2., 0., 0.))
    scene.box('pilot', 'flesh', (58, 12, 49), kind='player', mass=70.)
    commands = {
        0: (Action('weather', vector=(.7, 0., 0.), duration=90),),
        64: (Action('wind', vector=scene.vector(-16., 0., 4.), duration=90),),
    }
    for step in range(130):
        direction = scene.vector(1. if step < 84 else -1., .2, 0.)
        commands[step] = (*commands.get(step, ()), Action('fly', target='pilot', vector=direction))
    return commands, (0, 16, 44, 64, 84, 111, 130)


def _heat_recipe(scene):
    scene.box('ember', 'dry_wood', (49, .75, 48), temp=402., burning=True, fire_intensity=.9,
              fuel=.37 + .02 * scene.seed_offset, static=True)
    for offset, wetness in enumerate((.05, .22, .8)):
        scene.box(f'fuel_{offset}', 'live_wood', (53 + offset * 5, .75, 48),
                  wetness=wetness, temp=170., static=True)
    scene.box('wet_baffle', 'rock', (54, 2., 56), half=(.8, 2., 1.3), static=True)
    if scene.rotated:
        scene.box('stone_divider', 'rock', (60, 1., 48), half=(.7, 1., 3.), static=True)
    scene.pool((62, 0, 66), 2.4, radius=2)
    scene.box('submerged_wood', 'dry_wood', (57, .8, 65), static=True)
    aim = scene.vector(24., 0., 0.)
    return {
        0: (Action('wind', vector=scene.vector(15., 0., 0.), duration=182),),
        42: (Action('fire', position=scene.pos(52, .75, 48), vector=aim, amount=154.),
             Action('fire', position=scene.pos(52, .75, 48), vector=aim, amount=169.)),
        86: (Action('weather', vector=(.83, 0., 0.), duration=150),),
        159: (Action('fire', position=scene.pos(51, .8, 65), vector=aim, amount=280.),),
        214: (Action('water', target='ember', amount=4.),),
    }, (0, 42, 86, 130, 159, 214, 265)


def _frost_recipe(scene):
    # 从夜间积冰开始，一个加速日周期经过临界温度，覆盖融冰。
    scene.world.day_ticks = 240
    scene.chunk.base_temp = -1.5 + .45 * scene.seed_offset
    if scene.rotated:
        scene.ground(lambda x, z: np.clip((61. - x) * .28, 0., 7.))
    pool, cells = scene.pool((70, 0, 52), 1.2, radius=2)
    pool.ice[cells] = .028 + .004 * scene.seed_offset
    scene.box('ice_crate', 'dry_wood', (68, 1.7, 41), mass=9., vel=scene.vector(1., 0., 0.))
    scene.box('falling_rock', 'rock', (68, 1.92, 54), mass=850., vel=(0., -5., 0.))
    return {146: (Action('water', position=scene.pos(71, 0, 43), amount=10.),)}, (0, 8, 38, 110, 146, 198)


def _quench_recipe(scene):
    scene.ground(lambda x, z: np.clip((65. - x) * .26, 0., 7.) + np.clip((x - 77.) * .25, 0., 5.))
    scene.box('heated_steel', 'metal', (53, 3.65, 77), static=True, temp=390. + scene.seed_offset * 10.)
    scene.box('dry_tinder', 'cloth', (54, 3.65, 77), static=True, temp=155.)
    scene.box('downhill_stock', 'dry_wood', (63, 1.1, 77), static=True)
    if scene.rotated:
        scene.box('porch', 'rock', (52, 6, 74), static=True, half=(3., .5, 4.))
    return {
        1: (Action('fire', vector=scene.vector(12., 0., 0.), position=scene.pos(44, 3.65, 77), amount=72.),),
        22: (Action('water', target='heated_steel', amount=15.),),
        80: (Action('water', position=scene.pos(58, 0, 78), amount=28.),),
    }, (0, 22, 40, 80, 132, 220)


def _conductivity_recipe(scene):
    scene.pool((58, 0, 62), .52 + .025 * scene.seed_offset, radius=2)
    scene.box('conductive_rod', 'metal', (58, 1.3, 62), half=(1., 1.3, 1.), static=True)
    scene.box('water_listener', 'flesh', (62, .6, 62), static=True, kind='character')
    scene.box('shore_listener', 'flesh', (79, .6, 65), static=True, kind='character')
    scene.box('bank_fuel', 'live_wood', (69, 1., 56), static=True)
    if scene.rotated:
        scene.box('bank_boulder', 'rock', (70, 1., 64), half=(1., 1., 3.), static=True)
    return {
        0: (Action('weather', vector=(.95, .8, 0.), region=scene.region, duration=123),),
        8: (Action('lightning', target='conductive_rod', position=scene.pos(58, 2., 62), amount=1.),),
    }, (0, 8, 44, 100, 140)


def _boundary_threshold_rows(pool, key, index):
    from worldmodel.sim.stage_c_matter import EVAPORATION_HEAT, MAX_HEAT_DOSE

    horizon = 12
    for threshold, rule in (('wet_heat', 'R05-02'), ('ice_load', 'R05-06')):
        for side, sign in (('below', -1), ('above', 1)):
            scene = _RecipeScene(key, pool, index, threshold)
            x = 54. + scene.seed_offset
            interventions = {}
            if threshold == 'wet_heat':
                material = 'cloth' if scene.rotated else 'dry_wood'
                wetness = .16 + scene.seed_offset * .075
                scene.box('threshold_target', material, (x, .75, 62.), temp=40. + scene.seed_offset,
                          wetness=wetness, static=True)
                # 裸露物体的火线在无雨时无衰减，反解热量饱和后落在蒸干线两侧。
                desired = EVAPORATION_HEAT * wetness + sign * 2.
                raw = -MAX_HEAT_DOSE * log1p(-desired / MAX_HEAT_DOSE)
                interventions[0] = (Action('fire', position=scene.pos(x - 4., .75, 62.),
                                           vector=scene.vector(8., 0., 0.), amount=raw),)
            else:
                depth = .8
                thickness = .016 + scene.seed_offset * .004
                scene.chunk.base_temp = -8.
                chunk, cells = scene.pool((x, 0., 62.), depth, radius=1)
                chunk.ice[cells] = thickness
                scene.box('threshold_target', 'rock' if scene.rotated else 'dry_wood',
                          (x, depth + .5, 62.), mass=3800. * thickness + sign * 2.,
                          static=True)
            captures = list(_trace_stages(scene.world, interventions, horizon, capture=set(range(horizon))))
            yield {
                **_header('Causal-MoE-F', pool, key, f'{threshold}-{side}', recipe=threshold),
                'profile': 'training',
                'scenario': threshold,
                'rules': [rule],
                'threshold': threshold,
                'threshold_side': side,
                'horizon_ticks': horizon,
                'input': captures[0][0],
                'frames': [frame for _, frame in captures],
            }


def _training_causal_rows(pool, key, index):
    for row in _causal_rows(pool, key, index, horizons=(1, 4, 12)):
        yield {**row, 'profile': 'training', 'scenario': 'thermal_thresholds', 'rules': ['R05-04']}
    yield from _boundary_threshold_rows(pool, key, index)
    recipes = {
        'weather': _weather_recipe,
        'wind_smoke': _wind_smoke_recipe,
        'river_motion': _river_recipe,
        'heat_rain': _heat_recipe,
        'frost': _frost_recipe,
        'quench': _quench_recipe,
        'conductivity': _conductivity_recipe,
    }
    for name, configure in recipes.items():
        scene = _RecipeScene(key, pool, index, name)
        interventions, starts = configure(scene)
        capture = {step for start in starts for step in range(start, start + 4)}
        frames = _trace_stages(scene.world, interventions, max(capture) + 1, capture=capture)
        for start in starts:
            window = list(islice(frames, 4))
            before, _ = window[0]
            yield {
                **_header('Causal-MoE-F', pool, key, f'{name}-{start}', recipe=name),
                'profile': 'training',
                'scenario': name,
                'rules': list(_RECIPE_RULES[name]),
                'horizon_ticks': len(window),
                'input': before,
                'frames': [frame for _, frame in window],
            }


def _training_timeskip_rows(pool, key, index):
    from worldmodel.sim.engine import Simulator

    for scenario in ('dry', 'rain'):
        world, region, source_pos = _return_world(key, pool, index)
        simulator = Simulator(world)
        receiver = world.entities['receiver']
        receiver.temp = 250. + coordinate_value(key, 'revisit-receiver', *region) % 6
        world.add(Entity('neighbor_fire', 'dry_wood', source_pos, temp=375.,
                         fire_intensity=.85, burning=True, fuel=.65, static=True))
        wind = (15., 0., 0.) if pool is SeedPool.TRAINING else (0., 0., 15.)
        pond = world.chunk(region)
        pond.base_temp = -1.
        pond.water_depth[19:22, 19:22] = pond.base_water_depth[19:22, 19:22] = .75
        pond.ice[19:22, 19:22] = .03
        before = _snapshot(world, region=region, baselines=True)
        checkpoints = tuple(seconds * TICK_RATE for seconds in TRAINING_RETURN_SECONDS)
        interventions = {1: (Action('wind', vector=wind, duration=12 * TICK_RATE),)}
        if scenario == 'rain':
            interventions[11 * TICK_RATE] = (Action('weather', vector=(.92, 0., 0.), duration=70 * TICK_RATE),)
            interventions[180 * TICK_RATE] = (Action('weather', vector=(.75, 0., 0.), region=region,
                                                       duration=180 * TICK_RATE),)
        history = []
        for tick in range(1, checkpoints[-1] + 1):
            actions = interventions.get(tick, ())
            simulator.step(actions)
            if actions:
                history.append({'tick': world.tick, 'actions': _json_value(actions)})
            if tick not in checkpoints:
                continue
            name = f'return_{scenario}'
            crossings = simulator.records.entering(region, before['tick'], world.tick)
            yield {
                **_header('TimeSkip-T', pool, key, f'{name}-{tick}-ticks', recipe=name),
                'profile': 'training',
                'scenario': scenario,
                'rules': list(_RECIPE_RULES[name]),
                'elapsed_ticks': tick,
                'input': {
                    'region': list(region),
                    'snapshot': before,
                    'crossings': _json_value(crossings),
                    'interventions': history.copy(),
                },
                'target': _snapshot(world, region=region, baselines=True),
            }


def iter_samples(
    pool: SeedPool, family: str, *, count: int, start: int = 0, profile: str = 'smoke'
) -> Iterator[dict]:
    """count 表示各用途的种子数量，每个种子派生多条固定配方样本。"""
    if not isinstance(pool, SeedPool) or pool not in _SPLITS:
        raise ValueError("只允许为训练或开发用途制样")
    if type(count) is not int or count < 1 or type(start) is not int or start < 0:
        raise ValueError("count 必须为正整数，start 必须为非负整数")
    if profile not in PROFILES:
        raise ValueError(f'未知制样配方：{profile!r}')
    seed_for(pool, start + count - 1)
    builders = {
        "Chunk-G": _chunk_rows,
        "Causal-MoE-F": _training_causal_rows if profile == 'training' else _causal_rows,
        "TimeSkip-T": _training_timeskip_rows if profile == 'training' else _timeskip_rows,
    }
    if family not in builders:
        raise ValueError(f"未知样本类型：{family!r}")
    for index in range(start, start + count):
        rows = builders[family](pool, WorldKey(seed_for(pool, index)), index)
        for row in rows:
            if profile == 'training' and family == 'Chunk-G':
                row = {**row, 'profile': profile, 'scenario': row['variant'], 'rules': ['R01-01', 'R01-02']}
            yield row


def _json_line(value) -> bytes:
    return (json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False,
                       sort_keys=True) + "\n").encode("utf-8")


def _write_shard(directory, name, split, family, rows):
    path = directory / name
    with path.open("wb") as raw, gzip.GzipFile(
        filename="", mode="wb", compresslevel=4, fileobj=raw, mtime=0
    ) as shard:
        for row in rows:
            shard.write(_json_line(row))
    return {
        "file": name,
        "family": family,
        "split": split,
        "rows": len(rows),
        "sha256": sha256(path.read_bytes()).hexdigest(),
    }


def _check_versions(record: dict) -> None:
    for field, expected in (
        ("dataset_version", DATASET_VERSION),
        ("generator_version", GENERATOR_VERSION),
        ("reference_version", REFERENCE_VERSION),
    ):
        if type(record.get(field)) is not int or record[field] != expected:
            raise ValueError(f"不支持的样本版本：{field}={record.get(field)!r}")


def read_manifest(path: Path) -> dict:
    manifest = json.loads(Path(path).read_text(encoding="utf-8"))
    _check_versions(manifest)
    if not isinstance(manifest.get("shards"), list) or not manifest["shards"]:
        raise ValueError("清单没有样本分片")
    if manifest.get('profile', 'smoke') not in PROFILES:
        raise ValueError('清单的制样配方无效')
    return manifest


def read_shard(directory: Path, shard: dict) -> tuple[dict, ...]:
    """逐片核对校验值、行数、来源与时序后，返回 S2 可消费的样本。"""
    name = shard.get("file")
    if not isinstance(name, str) or Path(name).name != name or not name.endswith(".jsonl.gz"):
        raise ValueError(f"无效分片文件名：{name!r}")
    try:
        encoded = (Path(directory) / name).read_bytes()
        if sha256(encoded).hexdigest() != shard.get("sha256"):
            raise ValueError(f"分片 SHA-256 不匹配：{name}")
        rows = tuple(json.loads(line) for line in gzip.decompress(encoded).splitlines())
        if not rows or len(rows) != shard.get("rows"):
            raise ValueError(f"分片样本数量不匹配：{name}")
        for row in rows:
            _check_versions(row)
            if row["family"] != shard["family"] or row["split"] != shard["split"]:
                raise ValueError(f"分片内样本用途或类型不一致：{name}")
            if row.get('profile', 'smoke') != shard.get('profile', 'smoke'):
                raise ValueError(f'分片内制样配方不一致：{name}')
            if row["split"] not in _SPLITS.values():
                raise ValueError(f"无效样本用途：{row['split']}")
            check_provenance(row, row["split"])
            _validate_payload(row)
        return rows
    except (OSError, EOFError, KeyError, TypeError) as error:
        raise ValueError(f"无法读回样本分片 {name}：{error}") from error


def _validate_payload(row):
    if not isinstance(row["id"], str) or not row["id"]:
        raise ValueError("样本缺少编号")
    match row["family"]:
        case "Chunk-G":
            boundaries = row["input"]["boundaries"]
            if set(boundaries) != {"south", "north", "west", "east"}:
                raise ValueError("区块样本缺少共享边界")
            cells, vertices = SURFACE_CELLS, SURFACE_CELLS + 1
            target = row["target"]
            grids = [
                (target["height"], (vertices, vertices)),
                (target["water_depth"], (cells, cells)),
                (target["water_flow"], (cells, cells, 2)),
                (target["biome_weights"], (vertices, vertices, 3)),
            ]
            for boundary in boundaries.values():
                grids.extend([
                    (boundary["height"], (vertices,)),
                    (boundary["biome_weights"], (vertices, 3)),
                ])
            for values, shape in grids:
                grid = np.asarray(values, dtype=float)
                if grid.shape != shape or not np.isfinite(grid).all():
                    raise ValueError(f"区块样本格网应为 {shape}，且数值必须有限")
        case "Causal-MoE-F":
            frames = row["frames"]
            if not frames or len(frames) != row["horizon_ticks"]:
                raise ValueError("因果样本长度不符")
            start = _validated_snapshot(row["input"], row)
            for tick, frame in enumerate(frames, start.tick + 1):
                stages = frame["stages"]
                if frame["tick"] != tick or [stage["phase"] for stage in stages] != list("ABCD"):
                    raise ValueError("因果样本未按连续世界步和 A→B→C→D 排序")
                for stage in stages:
                    if _validated_snapshot(stage["state"], row).tick != tick:
                        raise ValueError("因果阶段状态与当前世界步不符")
        case "TimeSkip-T":
            before = _validated_snapshot(row["input"]["snapshot"], row)
            after = _validated_snapshot(row["target"], row)
            start, end = before.tick, after.tick
            region = tuple(row["input"]["region"])
            crossings = row["input"]["crossings"]
            event_ticks = [event["tick"] for event in crossings]
            if (before.chunks.keys() != {region} or after.chunks.keys() != {region}
                    or not start < end or end - start != row["elapsed_ticks"]
                    or event_ticks != sorted(event_ticks)
                    or any(not start < tick <= end for tick in event_ticks)
                    or any(tuple(event["to_region"]) != region for event in crossings)):
                raise ValueError("离屏区块、时长或跨区事件不符")
            interventions = row['input'].get('interventions', ())
            action_ticks = [item['tick'] for item in interventions]
            if action_ticks != sorted(set(action_ticks)) or any(not start < tick <= end for tick in action_ticks):
                raise ValueError('离屏干预时刻超出样本范围或顺序无效')
            for entry in interventions:
                for action in entry['actions']:
                    action_from_dict(action)
        case _:
            raise ValueError(f"未知样本类型：{row['family']!r}")


def sample_world_from_dict(data: dict) -> WorldState:
    """恢复制样时的固定河床和补给水深，以及当前世界状态。"""
    world = world_from_dict(data)
    for entry in data['chunks']:
        chunk = world.chunks[tuple(entry['coord'])]
        for field in ('base_height', 'base_water_depth'):
            if field not in entry:
                continue
            values = np.asarray(entry[field], dtype=float)
            grid = getattr(chunk, field)
            if values.shape not in ((), grid.shape) or not np.isfinite(values).all():
                raise ValueError(f'无效的初始格网：{field}')
            grid[:] = values
    return world


def _validated_snapshot(state, row):
    world = sample_world_from_dict(state)
    if world.key != WorldKey(row["seed"], row["generator_version"]):
        raise ValueError("状态快照与样本世界种子或版本不一致")
    return world


def export_dataset(
    directory: Path, *, count: int = 1, start: int = 0, shard_size: int = 4, profile: str = 'smoke',
) -> Path:
    """先写入临时目录，通过逐片读回和隔离核查后发布整个目录。"""
    directory = Path(directory)
    if type(shard_size) is not int or shard_size < 1:
        raise ValueError("shard_size 必须为正整数")
    if directory.exists() and (not directory.is_dir() or any(directory.iterdir())):
        raise FileExistsError(f"样本输出目录已有内容：{directory}")
    if type(count) is not int or count < 1 or type(start) is not int or start < 0:
        raise ValueError('count 必须为正整数，start 必须为非负整数')
    if profile not in PROFILES:
        raise ValueError(f'未知制样配方：{profile!r}')
    for pool in _SPLITS:
        seed_for(pool, start + count - 1)
    audit_against_frozen(
        {'split': split, 'seed': seed_for(pool, start), 'layout_family': layout}
        for pool, split in _SPLITS.items()
        for layout in (*_LAYOUTS[pool].values(), *(
            layouts[int(pool)] for layouts in _RECIPE_LAYOUTS.values() if profile == 'training'
        ))
    )
    directory.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".samples-", dir=directory.parent) as temporary:
        staging = Path(temporary) / "dataset"
        staging.mkdir()
        shards = []
        for pool, split in _SPLITS.items():
            for family in SAMPLE_FAMILIES:
                iterator = iter_samples(pool, family, count=count, start=start, profile=profile)
                for number, rows in enumerate(iter(lambda: list(islice(iterator, shard_size)), [])):
                    name = f"{split}-{family.lower()}-{number:06d}.jsonl.gz"
                    shards.append({**_write_shard(staging, name, split, family, rows), 'profile': profile})
        manifest = {
            "dataset_version": DATASET_VERSION,
            "generator_version": GENERATOR_VERSION,
            "reference_version": REFERENCE_VERSION,
            'profile': profile,
            "shards": shards,
        }
        path = staging / "manifest.json"
        path.write_bytes(_json_line(manifest))
        audit_manifest(path)
        staging.replace(directory)
    return directory / "manifest.json"


def main() -> None:
    parser = argparse.ArgumentParser(description="导出并核对 S1 三类监督样本")
    parser.add_argument("output", type=Path, help="样本输出目录")
    parser.add_argument("--count", type=int, default=1, help="训练和开发各自的种子数量")
    parser.add_argument('--start', type=int, default=0, help='各用途的起始种子序号')
    parser.add_argument('--profile', choices=PROFILES, default='smoke', help='冒烟或正式制样配方')
    parser.add_argument("--shard-size", type=int, default=4, help="单个分片中的最大样本条数")
    args = parser.parse_args()
    print(export_dataset(args.output, count=args.count, start=args.start,
                         shard_size=args.shard_size, profile=args.profile))


if __name__ == "__main__":
    main()
