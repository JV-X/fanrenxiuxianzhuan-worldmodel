"""B 簇的介质受力和受控运动合同，由同一套参考入口制样。"""

from math import hypot
from random import Random

import numpy as np

from worldmodel.chunks.m2_geography import STAR_SEA_CENTER_XZ, sea_at
from worldmodel.ml.m2_candidate_trace import CandidateTrace
from worldmodel.ml.model_stage_b import CHANNELS, FEATURE_COUNT, StageB
from worldmodel.schema.cultivation_practice import CultivationPractice
from worldmodel.schema.protocol import Action
from worldmodel.schema.units import DT
from worldmodel.schema.world_state import ZERO_VECTOR, Entity, WorldKey, WorldState
from worldmodel.sim import m2_motion
from worldmodel.sim.geometry import add, scale, subtract
from worldmodel.sim.stage_b_physics import _approach, step


_MODES = ("medium_response", "ocean_swim", "sword_flight")
_MEDIUM_FEATURES = (
    "body_friction", "floor_friction", "floor_wetness", "floor_ice_log", "floor_normal_y",
    "water_depth_log", "relative_water_height_asinh", "immersion", "material_density_log", "motion_mass_log",
    "volume_per_mass_log", "ground_actor", "cloth", "relative_wind_x_share", "relative_wind_y_share",
    "relative_wind_z_share", "body_half_x_log_ratio", "body_half_y_log_ratio", "body_half_z_log_ratio",
    "relative_wind_speed_log", "body_speed_log", "surface_current_speed_log", "water_depth_per_body_log",
    "height_over_bed_per_body_asinh", "body_xy_area_share", "body_xz_area_share", "body_yz_area_share",
    "projected_area_share",
)
_CONTROL_FEATURES = (
    "control_velocity_x_mps", "control_velocity_y_mps", "control_velocity_z_mps",
    "control_direction_x", "control_direction_y", "control_direction_z",
    "control_medium_x_mps", "control_medium_y_mps", "control_medium_z_mps",
    "control_requested_speed_mps", "control_mass_kg", "capacity_kg", "control_speed_limit_mps",
    "clearance_to_surface_or_ceiling_m", "control_starting", "control_supported",
)
PHYSICS_FEATURES = (*_MEDIUM_FEATURES, *_MODES, *_CONTROL_FEATURES)
PHYSICS_TARGETS = (*CHANNELS, "controlled_delta_mps")
PHYSICS_SOURCES = (
    "chunks/m2_geography.py", "chunks/macro_map.py", "ml/m2_physics_candidate.py", "ml/model_stage_b.py",
    "ml/model_stage_b_data.py", "schema/cultivation_practice.py", "schema/materials.py", "schema/protocol.py",
    "schema/units.py", "schema/world_state.py", "sim/geometry.py", "sim/m2_motion.py", "sim/stage_b_physics.py",
)


def _medium_inputs(rows):
    return np.column_stack((rows, np.ones(len(rows), dtype=np.float32),
                            np.zeros((len(rows), len(_MODES) - 1 + len(_CONTROL_FEATURES)), dtype=np.float32)))


def _controlled_inputs(current, conditions):
    return (
        *((0.,) * FEATURE_COUNT), *(float(conditions.mode == key) for key in _MODES),
        *current, *conditions.direction, *conditions.medium, conditions.requested_speed, conditions.motion_mass,
        conditions.capacity, conditions.speed_limit, conditions.clearance, float(conditions.starting),
        float(conditions.supported),
    )


class PhysicsCandidate:
    """以 B 权重替代连续响应，保留上游权限和下游扫掠碰撞。"""

    def __init__(self, trace: CandidateTrace):
        checkpoint = trace.summary(sample_limit=0)["checkpoints"].get("B", {})
        config = checkpoint.get("config", {})
        if (config.get("inputs"), config.get("outputs")) != (len(PHYSICS_FEATURES), len(PHYSICS_TARGETS)):
            raise ValueError("B 受力候选权重需匹配介质与受控运动合同")
        self._trace = trace

    def _predict(self, rows, tick):
        values = self._trace.predict("B", np.asarray(rows, dtype=np.float32), tick=tick)
        if values.shape != (len(rows), len(PHYSICS_TARGETS)) or not np.isfinite(values).all():
            raise ValueError("B 受力候选输出无效")
        return values

    def __call__(self, world, context):
        tick = world.tick
        medium = StageB(lambda rows: self._predict(_medium_inputs(rows), tick)[:, :len(CHANNELS)])

        def controlled_response(current, target, budget, conditions):
            delta = subtract(target, current)
            requested = hypot(*delta)
            if not requested:
                return target
            row = _controlled_inputs(current, conditions)
            learned = float(self._predict((row,), tick)[0, -1])
            distance = min(requested, budget, max(0., learned))
            return add(current, scale(delta, distance / requested))

        step(world, context, batch_response=medium.responses, controlled_response=controlled_response)


def physics_configuration(split, seed):
    random = Random(seed)
    sx, sz = STAR_SEA_CENTER_XZ
    if split == "training":
        layout = "m2-motion-west-ocean-north-flying-valleys"
        x, z = sx - random.uniform(100., 300.), sz + random.uniform(30., 200.)
        bx, bz = random.uniform(-2800., -1800.), random.uniform(2400., 3000.)
    elif split == "development":
        layout = "m2-motion-east-ocean-south-flying-plateaus"
        x, z = sx + random.uniform(100., 300.), sz - random.uniform(30., 200.)
        bx, bz = random.uniform(1800., 2800.), random.uniform(-3000., -2400.)
    else:
        raise ValueError("B 运动仅接受训练和开发来源")
    depth = sea_at(WorldKey(seed), (x, 0., z))["sea_depth_m"]
    if depth <= 4.:
        raise ValueError("B 运动样本海图未找到连续水柱")
    y = -min(depth * .4, random.uniform(3., 75.))
    return layout, {
        "development": split == "development",
        "positions": [
            [x, y, z], [x + .17, -.035, z + .36],
            [bx, .875, bz], [bx + 9., random.uniform(310., 1450.), bz + 7.],
            [bx + 17., random.uniform(1950., 1997.), bz + 11.],
        ],
    }


def _controlled_frames(key, position, index, rng):
    swimming = index < 2
    opening_ocean = sea_at(key, position) if swimming else None
    floor = opening_ocean["seabed_m"] if swimming else 0.
    world = WorldState(key, flat_ground=floor)
    world.cultivation_practice = CultivationPractice(realm=1, mana=100.)
    initial_vertical_speed = float(rng.uniform(-1.4, .8)) if index != 1 else .85
    initial_velocity = (float(rng.uniform(-2., 2.)), initial_vertical_speed, float(rng.uniform(-2., 2.)))
    if index > 2:
        direction_x = float(rng.choice((-1., 1.)))
        initial_velocity = (direction_x * float(rng.uniform(25.1, 35.)), float(rng.uniform(-11., 17.)),
                            float(rng.uniform(-10., 10.)))
    player = Entity("player", "flesh", tuple(position), half=(.32, .875, .32), mass=70., kind="player",
                    stance="swimming" if swimming else "ground" if index == 2 else "flying", vel=initial_velocity)
    world.add(player)
    if index > 2:
        kind = "sword" if index == 3 else "flying_sword"
        world.add(Entity("sword", "metal", player.pos, kind=kind, mass=3., attached_to=player.id))
    supported = index == 2
    payload = float(rng.uniform(0., 23. if index == 2 else 50.))
    direction = (float(rng.uniform(-1., 1.)), float(rng.uniform(.15, .95)), float(rng.uniform(-1., 1.)))
    local_wind = tuple(map(float, rng.uniform(-14., 14., size=3)))
    frames = []

    def reference(current, target, budget, conditions):
        features = _controlled_inputs(current, conditions)
        revised = _approach(current, target, budget)
        change = hypot(*subtract(revised, current))
        frames.append({"features": list(features), "targets": [0.] * len(CHANNELS) + [change]})
        return revised

    for tick in range(16):
        # 继续、改向、收势三种状态都来自真实受控运动入口。
        control = None
        if tick < 12:
            vector = direction if tick < 8 else (-direction[0], direction[1], -direction[2])
            kind = ("move" if index == 1 else "dive") if swimming else ("fly" if index != 4 else "waypoint")
            control = Action(kind, player.id, vector=vector, amount=18.)
        surface = world.surface(player.pos[0], player.pos[2])
        ocean = sea_at(key, player.pos) if swimming else None
        wind = m2_motion.flight_wind(player.pos, surface, local_wind)
        moved, _ = m2_motion.integrate_m2_motion(world, player, control, ZERO_VECTOR, payload, surface, wind,
                                                supported=supported, ocean=ocean, response=reference)
        if not moved:
            break
        player.pos = add(player.pos, scale(player.vel, DT))
        supported = False
    return frames


def physics_frames(key, configuration):
    # M1 的受力曲线继续从原参考函数读标签，M2 的受控速度走同一物理入口。
    from worldmodel.ml.model_stage_b_data import _sample

    random = np.random.default_rng(key.seed)
    index_start = int(random.integers(0, 256)) * 36
    frames = []
    for index in range(index_start, index_start + 36):
        features, targets, _, _ = _sample(random, index, configuration["development"])
        row = (*features, 1., 0., 0., *(0.,) * len(_CONTROL_FEATURES))
        frames.append({"features": list(row), "targets": [*targets, 0.]})
    for index, position in enumerate(configuration["positions"]):
        frames.extend(_controlled_frames(key, position, index, random))
    return frames
