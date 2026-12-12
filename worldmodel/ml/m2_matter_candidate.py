"""M2 簇 C 的接触、命中后热量和相交阵面强度。"""

from math import cos, nextafter, sin
from random import Random

import numpy as np

from worldmodel.ml.matter_features import CONTACT_ENVIRONMENT, STATE_FIELDS, contact_features, contact_state
from worldmodel.schema.cultivation_practice import CultivationPractice
from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.protocol import Action, StepContext
from worldmodel.schema.units import CHUNK_SIZE_M
from worldmodel.schema.world_state import Entity, WorldState
from worldmodel.sim import stage_c_matter as matter
from worldmodel.sim.m2_magic import MagicState, apply_magic, reference_thermal
from worldmodel.sim.m2_relics import Relics, reference_blend_channels


C_RECIPE_ID = "contact-spell-heat-formation-overlap-v1"
C_SOURCES = ("ml/m2_matter_candidate.py", "ml/matter_features.py", "sim/stage_c_matter.py",
             "sim/stage_c_water.py", "sim/m2_magic.py", "sim/m2_relics.py", "sim/geometry.py",
             "schema/materials.py", "schema/world_state.py", "schema/units.py")
_SPELL_CHANNELS = ("fire", "water", "ice", "lightning")
_FORMATION_CHANNELS = ("physical", "visible", "spirit")
_CONTACT_INPUTS = (*CONTACT_ENVIRONMENT, *(f"before_{name}" for name in STATE_FIELDS),
                   "air_temperature_gap", "water_temperature_gap", "oxygen_available")
_SPELL_INPUTS = (*(f"channel_{name}" for name in _SPELL_CHANNELS), "settled_power", "target_temp", "medium_temp",
                 "conductivity", "target_is_metal", "target_fire", "target_wetness")
_FORMATION_INPUTS = (*(f"prior_{key}" for key in _FORMATION_CHANNELS),
                     *(f"incoming_{key}" for key in _FORMATION_CHANNELS))
_TASKS = {"contact": _CONTACT_INPUTS, "spell": _SPELL_INPUTS, "formation": _FORMATION_INPUTS}
C_FEATURES = (*(f"task_{name}" for name in _TASKS),
              *(f"{task}_{name}" for task, fields in _TASKS.items() for name in fields))
_CONTACT_OUTPUTS = ("wetness_delta", "temperature_delta", "fire_intensity_delta", "surface_ice_delta", "steam")
_SPELL_OUTPUTS = ("spell_temperature_change",)
_FORMATION_OUTPUTS = tuple(f"formation_{key}" for key in _FORMATION_CHANNELS)
_OUTPUTS = dict(contact=_CONTACT_OUTPUTS, spell=_SPELL_OUTPUTS, formation=_FORMATION_OUTPUTS)
C_TARGETS = tuple(name for fields in _OUTPUTS.values() for name in fields)
_CONTACT_END = len(_CONTACT_OUTPUTS)
_SPELL_COLUMN = C_TARGETS.index(_SPELL_OUTPUTS[0])
_FORMATION_START = C_TARGETS.index(_FORMATION_OUTPUTS[0])


def _features(task, values):
    return [*(float(name == task) for name in _TASKS),
            *(value for name, fields in _TASKS.items() for value in (values if name == task else (0.,) * len(fields)))]


def _row(task, values, after, tick):
    targets = [value for name, fields in _OUTPUTS.items() for value in (after if name == task else (0.,) * len(fields))]
    return {"tick": tick, "features": _features(task, values), "targets": targets}


def _contact_inputs(entity, contact):
    state = contact_state(entity)
    return (*contact_features(entity, contact), *state, contact.air.temp - state[1],
            contact.water_temp - state[1], float(contact.oxygen_available))


def _thermal_inputs(channel, target, power, medium_temp):
    return (*(float(channel == name) for name in _SPELL_CHANNELS), power, target.temp, medium_temp,
            MATERIALS[target.material].conductivity, float(target.material == "metal"),
            target.fire_intensity, target.wetness)


def _blend_inputs(prior, active):
    return tuple(source[key] for source in (prior, active) for key in _FORMATION_CHANNELS)


class MatterCandidate:
    """以同一份 C 权重求解连续量，离散的动作资格与实体身份由模拟器结算。"""

    def __init__(self, trace):
        config = trace.summary(sample_limit=0)["checkpoints"].get("C", {}).get("config", {})
        if (config.get("inputs"), config.get("outputs")) != (len(C_FEATURES), len(C_TARGETS)):
            raise ValueError(f"C 候选需要 {len(C_FEATURES)} 输入和 {len(C_TARGETS)} 输出的权重")
        self._trace = trace

    def _predict(self, task, inputs, tick):
        rows = np.asarray([_features(task, values) for values in inputs], dtype=np.float32)
        output = self._trace.predict("C", rows, tick=tick)
        if output.shape != (len(rows), len(C_TARGETS)) or not np.isfinite(output).all():
            raise ValueError("C 候选输出包含非有限数值或形状不匹配")
        return output

    def __call__(self, world, context):
        def settle(entities, contacts):
            if not entities:
                return
            samples = [_contact_inputs(entity, contacts[entity.id]) for entity in entities]
            output = self._predict("contact", samples, world.tick)[:, :_CONTACT_END]
            for entity, values in zip(entities, output, strict=True):
                self._apply_contact(entity, contacts[entity.id], values)

        matter.step(world, context, settle=settle)

    @staticmethod
    def _apply_contact(entity, contact, values):
        wet_delta, temp_delta, fire_delta, ice_delta, steam = map(float, values)
        wet = contact.rain > 0. or contact.immersion > 0. or contact.splash > 0.
        if wet:
            entity.wetness = min(1., entity.wetness + max(0., wet_delta))
        else:
            entity.wetness = max(0., entity.wetness + min(0., wet_delta))
        before_temp = entity.temp
        endpoints = [before_temp, contact.air.temp]
        if wet:
            # 水只移走热量。暖水不会把冷物件加热到其液温。
            endpoints.append(min(before_temp, contact.water_temp))
        entity.temp = max(min(endpoints), min(max(endpoints), before_temp + temp_delta))
        if contact.immersion >= 1. or not contact.oxygen_available:
            entity.fire_intensity = 0.
            entity.burning = False
        elif entity.burning and wet:
            entity.fire_intensity = max(0., entity.fire_intensity + min(0., fire_delta))
        if contact.air.temp < 0. and entity.wetness > 0.:
            entity.surface_ice = min(.03, entity.surface_ice + max(0., ice_delta))
        elif contact.air.temp > 0.:
            entity.surface_ice = max(0., entity.surface_ice + min(0., ice_delta))
        if wet and before_temp > max(60., contact.water_temp):
            available = max(0., max(before_temp, contact.air.temp) - entity.temp) / matter.EVAPORATION_HEAT
            contact.steam = max(0., min(available, steam))

    def thermal(self, channel, target, power, medium_temp, tick):
        if power <= 0. or (channel == "water" and target.temp <= medium_temp):
            return 0.
        inputs = _thermal_inputs(channel, target, power, medium_temp)
        change = float(self._predict("spell", (inputs,), tick)[0, _SPELL_COLUMN])
        if channel in {"fire", "lightning"}:
            return max(0., min(change, matter.MAX_TEMPERATURE))
        if channel == "water":
            return min(0., max(change, medium_temp - target.temp))
        return min(0., max(change, -100. - target.temp))

    def blend_channels(self, prior, active, tick):
        result = {}
        partial = []
        for index, key in enumerate(_FORMATION_CHANNELS):
            a, b = prior[key], active[key]
            if min(a, b) <= 0. or max(a, b) >= 1.:
                result[key] = max(a, b)
            else:
                partial.append((key, index, a, b))
        if partial:
            values = self._predict("formation", (_blend_inputs(prior, active),), tick)[0, _FORMATION_START:]
            for key, index, a, b in partial:
                upper = min(nextafter(1., 0.), a + b)
                result[key] = max(a, b, min(upper, float(values[index])))
        return result


def configure_matter(split, seed):
    """以不同地理片和轴向采集两种用途，源坐标仅用于可复演审计。"""
    random = Random(seed)
    if split == "training":
        layout = "m2-contact-thermal-eastern-cut"
        x, z = random.randrange(172, 224), random.randrange(302, 347)
        origin_x = x * CHUNK_SIZE_M + random.uniform(32., 56.)
        heading = random.uniform(-.24, .24)
        distances = (0., 5., 8., 12., 16., 20.)
    elif split == "development":
        layout = "m2-contact-thermal-western-shore-seam"
        x, z = random.randrange(-226, -173), random.randrange(-348, -303)
        origin_x = x * CHUNK_SIZE_M + random.uniform(116., 118.)
        heading = random.uniform(.24, .55)
        distances = (0., 6., 10., 16., 20., 24.)
    else:
        raise ValueError("C 簇样本用途无效")
    origin_z = z * CHUNK_SIZE_M + random.uniform(48., 63.)
    direction_x, direction_z = cos(heading), sin(heading)

    def point(offset, y=1.):
        return [origin_x + offset * direction_x, y, origin_z + offset * direction_z]

    positions = [point(distance) for distance in distances]
    contact_position = point(distances[3], .5)
    contacts = []
    materials = list(MATERIALS)
    random.shuffle(materials)
    for index, material in enumerate(materials):
        for mode in ("dry", "rain", "immersed", "frost", "thaw", "splash", "sealed"):
            contacts.append({"material": material, "mode": mode, "position": contact_position,
                             "temp": random.choice((random.uniform(5., 120.), random.uniform(270., 680.))),
                             "air": random.uniform(-18., -.1) if mode == "frost" else random.uniform(.1, 42.),
                             "rain": random.uniform(.05, 1.) if mode in {"rain", "frost", "sealed"} else 0.,
                             "water": random.uniform(-12., 34.), "humidity": random.uniform(.15, .95),
                             "wind": random.uniform(0., 16.), "depth": random.uniform(.3, 1.5),
                             "wetness": random.uniform(.03, .85), "burning": index % 3 == 0 or mode == "immersed",
                             "splash": random.uniform(.05, 12.)})
    positions.append(contact_position)
    spells = []
    for spell in ("fire", "water", "ice", "blue_ice_flame", "lightning", "bane_lightning"):
        for index, material in enumerate(("dry_wood", "live_wood", "flesh", "metal", "ice", "rock")):
            spells.append({"spell": spell, "material": material, "power": random.uniform(.18, 1.),
                           "temp": random.uniform(680., 990.) if material == "metal" else random.uniform(36., 330.),
                           "water_temp": random.uniform(-4., 25.), "wetness": random.uniform(0., .16),
                           "opposed": index % 3 == 1, "conductive": index % 2 == 0})
    formations = [{"position": positions[index], "half": [.9, 2., .9], "energy": 50, "active": True,
                   "channels": {key: random.uniform(.08, .86) for key in _FORMATION_CHANNELS}}
                  for index in (1, 2, 4)]
    return layout, {"positions": positions, "wind_direction": [direction_x, 0., direction_z],
                    "contacts": contacts, "spells": spells,
                    "formations": formations}


def _contact_rows(world, case, wind_direction, record):
    position = tuple(case["position"])
    mode = case["mode"]
    combustible = MATERIALS[case["material"]].ignition is not None
    burning = combustible and case["burning"]
    entity = Entity("trial-object", case["material"], position, static=True, temp=case["temp"],
                    burning=burning, fire_intensity=.75 if burning else 0.,
                    wetness=case["wetness"], surface_ice=.019 if mode == "thaw" else 0.)
    world.add(entity)
    chunk, row, col = world.surface_cell(position[0], position[2])
    chunk.temp.fill(case["air"])
    chunk.humidity.fill(case["humidity"])
    chunk.rain.fill(case["rain"])
    chunk.wind[:] = tuple(case["wind"] * component for component in wind_direction)
    chunk.water_temp.fill(case["water"])
    if mode in {"immersed", "sealed"}:
        chunk.water_depth[row, col] = chunk.base_water_depth[row, col] = case["depth"]
    if mode == "sealed":
        container = Entity("m2:trial-case", "metal", position, kind="vented_container", sealed=True, static=True)
        world.add(container)
        entity.container_id = container.id

    def settle(entities, contacts):
        for entity in entities:
            contact = contacts[entity.id]
            before = contact_state(entity)
            inputs = _contact_inputs(entity, contact)
            matter.settle_contacts((entity,), contacts)
            changes = tuple(future - prior for prior, future in zip(before, contact_state(entity), strict=True))
            record("contact", inputs, (*changes, contact.steam))

    for tick in range(1, 4):
        actions = (Action("water", target=entity.id, amount=case["splash"]),) if mode == "splash" and tick == 1 else ()
        world.tick = tick
        matter.step(world, StepContext(actions), settle=settle)


def _spell_rows(world, case, positions, record):
    spell = case["spell"]
    player = Entity("player", "flesh", positions[0], kind="player")
    burning = MATERIALS[case["material"]].ignition is not None and case["opposed"] and spell != "fire"
    target = Entity("trial-target", case["material"], positions[3], burning=burning,
                    fire_intensity=.45 if burning else 0., temp=case["temp"], wetness=case["wetness"])
    world.add(player)
    world.add(target)
    chunk, _, _ = world.surface_cell(target.pos[0], target.pos[2])
    chunk.water_temp.fill(case["water_temp"])
    world.cultivation_practice = CultivationPractice(realm=4, mana=700.)
    status = {}
    if spell == "fire" and case["opposed"]:
        status["frozen"] = .35
    if spell == "bane_lightning" and case["opposed"]:
        status.update(ghost=.15, demonic=.15, ward=.4)
    world.magic_state = MagicState.from_dict({"targets": {target.id: status}})
    if spell in {"lightning", "bane_lightning"} and case["conductive"]:
        for index, position in enumerate(positions[3:6]):
            pool, water_row, water_col = world.surface_cell(position[0], position[2])
            pool.water_depth[water_row, water_col] = pool.base_water_depth[water_row, water_col] = 1.5
            if index:
                world.add(Entity(f"trial-neighbor-{index}", "metal", position, kind="structure"))

    def measure(channel, target, power, medium_temp, tick):
        delta = reference_thermal(channel, target, power, medium_temp, tick)
        record("spell", _thermal_inputs(channel, target, power, medium_temp), (delta,))
        return delta

    result = apply_magic(world, {"kind": "cast", "spell": spell, "strength": case["power"], "target": target.id},
                         thermal=measure)
    if not result["applied"]:
        raise RuntimeError(f"C 术法样本意外未命中：{result['reason']}")


def matter_frames(key, configuration):
    frames = []

    def record(task, features, targets):
        frames.append(_row(task, features, targets, len(frames) + 1))

    for case in configuration["contacts"]:
        _contact_rows(WorldState(key, flat_ground=0.), case, configuration["wind_direction"], record)
    positions = tuple(map(tuple, configuration["positions"]))
    for case in configuration["spells"]:
        _spell_rows(WorldState(key, flat_ground=0.), case, positions, record)

    def blend(prior, active, tick):
        signals = reference_blend_channels(prior, active)
        if any(0. < prior[key] < 1. and 0. < active[key] < 1. for key in _FORMATION_CHANNELS):
            record("formation", _blend_inputs(prior, active), tuple(signals[key] for key in _FORMATION_CHANNELS))
        return signals

    formations = {f"m2:trial-formation-{index}": spec for index, spec in enumerate(configuration["formations"])}
    relics = Relics.from_dict({"formations": formations})
    relics.blend_channels = blend
    for start, end in ((0, 5), (5, 0), (0, 3), (3, 5)):
        relics.formation_occlusion(positions[start], positions[end])
    return frames
