"""完整世界图的输入、监督和状态编码。"""

from collections import defaultdict
from math import cos, hypot, sin

import numpy as np

from stage2.actions import EFFORTS, _fire_axis, _ground_limit, _patrol_points, _point_distance_squared, _target_body, _view_angles
from stage2.dataset import CATEGORIES
from stage2.layouts import ENTITY_KINDS, REGION_NAMES, height_at
from stage2.weather import _lightning_draw, apply_weather

ENTITY_IDS = tuple(ENTITY_KINDS)
REGIONS = tuple(REGION_NAMES)
BEASTS = ENTITY_IDS[4:8]
PINES = ENTITY_IDS[8:]
PINE_NODES = slice(ENTITY_IDS.index(PINES[0]), len(ENTITY_IDS))
NODES = (*ENTITY_IDS, *REGIONS, *(f"fire-{key}" for key in BEASTS), *(f"smoke-{key}" for key in PINES))
INDEX = {key: index for index, key in enumerate(NODES)}
PHASES = CATEGORIES["phase"]
WEATHER = ("rain", "cloud", "light", "thunder")
VECTORS = ("position", "velocity", "direction")
SCALARS = ("injury", "moisture", "heat", "fire", "fire_exposure")
EVENT = {kind: index for index, kind in enumerate((
    "sword_qi", "lightning", "sword_qi_interrupt", "lightning_interrupt",
    "summon_arrival", "summon_rejected", "mo_jiao_encounter", "weather_lightning",
))}
ACTIVE, ALIVE, VEILED, BURNING, SCORCHED = range(5)
STATE = 14
BITS = 5
CONTEXT = 88
FIRE = slice(len(ENTITY_IDS) + len(REGIONS), len(NODES) - len(PINES))
WEATHER_NODES = slice(len(ENTITY_IDS), FIRE.start)
DEATH_ALIVE, DEATH_ORDINARY, DEATH_ENCOUNTER = range(3)
SMOKE = slice(FIRE.stop, len(NODES))
CAST = ("sword_qi", "lightning")
BEAST_SUCCESSOR = {"idle": "patrol", "patrol": "charging", "charging": "casting",
                   "casting": "recovering", "recovering": "patrol"}
SCALE = np.asarray([.01] * 3 + [.02] * 3 + [.02] * 3 + [.025, .008, .04, .03, .16], np.float32)
STEPS = np.broadcast_to(SCALE, (len(NODES), STATE)).copy()
STEPS[len(ENTITY_IDS):FIRE.start, :8] = [.018, .024, .024, .024, .025, .025, .025, .012]
STEPS[FIRE] = .1
STEPS[SMOKE] = .12


def _unit(values):
    length = hypot(*values)
    return np.asarray(values, np.float32) / max(length, 1e-6)


def _weather_values(values):
    return [*(values.get(key, 0.) for key in WEATHER), *(axis / 8 for axis in values.get("wind", (0., 0., 0.)))]


def smoke_by_tree(frame):
    particles = defaultdict(list)
    for particle in frame.get("smoke", {}).values():
        particles[particle.get("source_id")].append(particle)
    return particles


def phase_readiness(key, actor, patrol_delta):
    airborne = key.startswith("crow")
    age = {"charging": 18 if airborne else 30, "casting": actor.get("fire_duration_ticks", 76 if airborne else 120),
           "recovering": 27 if airborne else 34}.get(actor["phase"], 1)
    axes = (0, 1, 2) if airborne else (0, 2)
    return (actor.get("phase_tick", 0) + 1 - age) / 10, (hypot(*(patrol_delta[i] for i in axes)) - .17) * 10


class GraphCodec:
    def __init__(self, initial, *, consistent=False, calibrated_patrol=False):
        self.initial = initial
        self.consistent = consistent
        self.calibrated_patrol = calibrated_patrol
        self.routes = {}
        self.intents = {}
        self.fire_aims = {}
        self.fire_geometry = {}
        self.patrol_points = {}
        self.seed = initial["seed"]

    def encode(self, frame):
        state = np.zeros((len(NODES), STATE), np.float32)
        bits = np.zeros((len(NODES), BITS), np.float32)
        phase = np.zeros(len(NODES), np.int32)
        coords = np.zeros((len(NODES), 3), np.float32)
        for key, item in frame["entities"].items():
            if key not in ENTITY_IDS:
                continue
            j = INDEX[key]
            state[j, :9] = [axis / scale for field, scale in zip(VECTORS, (32, 32, 1), strict=True)
                            for axis in item.get(field, (0., 0., 0.))]
            state[j, 9:] = [item.get(field, 0.) for field in SCALARS]
            coords[j] = state[j, :3]
            bits[j] = [item.get(field, default) for field, default in (
                ("present", True), ("alive", True), ("veiled", False), ("burning", False), ("scorched", False),
            )]
            phase[j] = PHASES.index(item.get("phase", "idle"))
        for key in REGIONS:
            j = INDEX[key]
            item = frame["weather"][key]
            state[j, :7] = _weather_values(item)
            state[j, 7] = item.get("rain_history", 0.) / 12
            coords[j] = np.asarray(self.initial["regions"][key]["center"]) / 32
            bits[j, ACTIVE] = 1
        for key in BEASTS:
            j = INDEX[f"fire-{key}"]
            item = frame.get("fire_streams", {}).get(f"fire-{key}")
            coords[j] = coords[INDEX[key]]
            if item:
                anchor = np.asarray(item["start"])
                state[j, :11] = [*(anchor / 32), *((np.asarray(item["end"]) - anchor) / 16),
                                 *((np.asarray(item["intended_end"]) - anchor) / 16),
                                 item["radius"] / 2, item["effort"] / 2]
                bits[j, ACTIVE] = 1
        grouping = smoke_by_tree(frame)
        for key in PINES:
            j = INDEX[f"smoke-{key}"]
            particles = grouping.get(key, ())
            coords[j] = coords[INDEX[key]]
            if particles:
                state[j, :5] = [*(np.mean([item["position"] for item in particles], axis=0) / 32),
                                np.mean([item["density"] for item in particles]), len(particles) / 16]
                coords[j] = state[j, :3]
                bits[j, ACTIVE] = 1
        return state, bits, phase, coords

    def inputs(self, frame, actions, tick):
        state, bits, phase, coords = self.encode(frame)
        context = np.zeros((len(NODES), CONTEXT), np.float32)
        entity = frame["entities"]
        player = entity.get("han-li", {})
        player_position = np.asarray(player.get("position", (0., 0., 0.)), np.float32)
        weather_intent = None
        changed_weather = set()

        def weather_event(kind, _ids, **details):
            if kind == "weather_set":
                changed_weather.update(details["region_ids"])

        for action in actions:
            kind = action["kind"]
            if kind == "steer":
                self.routes.pop("han-li", None)
                intent = {**self.intents.get("han-li", {}), **action}
                if "velocity" not in action and any(axis in action for axis in ("throttle", "strafe", "lift")):
                    intent.pop("velocity", None)
                self.intents["han-li"] = intent
                context[0, 7:10] = [action.get("yaw", 0.), action.get("pitch", 0.), 1.]
            elif kind == "navigate":
                self.routes[action.get("entity", "han-li")] = action
                self.intents.pop(action.get("entity", "han-li"), None)
            elif kind == "aim_fire" and action.get("source") in BEASTS:
                self.fire_aims[action["source"]] = ("fire_direction", action["direction"]) if "direction" in action else (
                    "fire_aim", action["aim"])
            elif kind == "set_weather":
                if weather_intent is None:
                    weather_intent = {**frame, "weather": {
                        region: {**state, "target": dict(state.get("target", state))}
                        for region, state in frame["weather"].items()
                    }}
                apply_weather(weather_intent, action, weather_event)
            elif kind == "summon":
                name = action.get("target")
                if name in ENTITY_IDS:
                    row = context[INDEX[name]]
                    row[29] = 1.
                    row[30:33] = action.get("arrival_direction", (0., 0., 0.))
            elif kind == "cast" and action.get("spell", "sword_qi") in CAST:
                self.encode_cast(context, entity, action)

        for key, item in entity.items():
            if key not in ENTITY_IDS:
                continue
            row = context[INDEX[key]]
            position = item["position"]
            region = item.get("region")
            if region in REGIONS:
                row[14:21] = _weather_values(frame["weather"][region])
            ground = height_at(self.initial, position)
            row[22:25] = (item.get("phase_tick", 0) / 60, (position[1] - ground) / 8, ground / 16)
            row[25:28] = (np.asarray(position) - player_position) / 8
            row[28] = tick % 24 / 24
            if key in self.routes:
                route = self.routes[key]
                delta = np.asarray(route["destination"]) - position
                row[:7] = [*(_unit(delta)), route["speed"] / 48, 0., 1., min(24, hypot(*delta)) / 8]
                row[13] = route.get("terrain_clearance", .55) / 4
                row[87] = float(route.get("auto_face", False))
                row[82] = float(self.consistent)
            else:
                intent = self.intents.get(key) or item.get("flight_controls", {})
                if intent:
                    row[:6] = [*(intent.get(field, 0.) for field in ("throttle", "strafe", "lift")),
                               float(intent.get("boost", False)), float(intent.get("brake", False)), 1.]
                    if "velocity" in intent:
                        row[9:13] = [*(axis / 24. for axis in intent["velocity"]), 1.]
                    elif key == "han-li":
                        yaw, pitch = _view_angles(item)
                        yaw += row[7]
                        pitch += row[8]
                        throttle, strafe, lift = row[:3]
                        forward = throttle * cos(pitch)
                        row[9:12] = [forward * sin(yaw) + strafe * cos(yaw), throttle * sin(pitch) + lift * .65,
                                     -forward * cos(yaw) + strafe * sin(yaw)]
            if key in BEASTS:
                if item.get("patrol_points"):
                    points = item["patrol_points"]
                elif item.get("phase") == "patrol":
                    if key not in self.patrol_points:
                        self.patrol_points[key] = _patrol_points(self.initial, key, item)
                    points = self.patrol_points[key]
                else:
                    points = ()
                if points:
                    target = points[item.get("patrol_index", 0) % len(points)]
                    row[83:87] = [*((np.asarray(target) - position) / 8), 1.]
                self._fire_context(frame, key, item, context, state, bits)
                if self.consistent:
                    offset = row[83:86] * 8
                    if self.calibrated_patrol and points and key.startswith("crow"):
                        offset[1] = max(target[1], height_at(self.initial, target) + 2.5) - position[1]
                    row[48:50] = phase_readiness(key, item, offset)
            if self.consistent and key in PINES and region in REGIONS:
                row[48 + REGIONS.index(region)] = 1.

        for key, related in (("mo-jiao", ("han-li", "nangong-wan")), ("zi-ling", ("han-li",))):
            for relation, other in enumerate(related):
                offset = (coords[INDEX[key]] - coords[INDEX[other]]) * 32
                context[INDEX[key], 48 + relation * 2:50 + relation * 2] = (hypot(offset[0], offset[2]) / 8,
                                                                            abs(offset[1]) / 4)

        for region in REGIONS:
            row = context[INDEX[region]]
            weather = (weather_intent or frame)["weather"][region]
            row[14:21] = _weather_values(weather.get("target", weather))
            row[21] = float(region in changed_weather)
            row[28] = tick % 24 / 24
            row[33] = _lightning_draw(self.seed, tick, region)
        for tree in PINES:
            row = context[INDEX[f"smoke-{tree}"]]
            row[:32] = context[INDEX[tree], :32]
            row[34:39] = [*state[INDEX[tree], :3], state[INDEX[tree], 12], bits[INDEX[tree], BURNING]]
            row[39] = tick % 12 / 12
        return {"state": state, "bits": bits, "phase": phase, "coords": coords, "context": context}

    def encode_cast(self, context, entities, action):
        caster = action.get("caster", "han-li")
        if caster not in entities:
            return
        origin = np.asarray(entities[caster]["position"]) + (0., .42, 0.)
        target = entities.get(action.get("target", action.get("aim_id")))
        aim = action.get("aim")
        direction = action.get("direction", action.get("aim_ray"))
        if direction is None:
            aim = _target_body(target)[0] if aim is None and target else aim
            direction = np.asarray(aim) - origin if aim is not None else entities[caster].get("direction", (1, 0, 0))
        direction = _unit(direction)
        effort = action.get("effort", 0.65)
        effort = float(np.clip(EFFORTS.get(effort, 0.) if isinstance(effort, str) else effort, 0., 1.))
        slot = CAST.index(action.get("spell", "sword_qi"))
        reach = 22. + effort * 12. if slot else 12. + effort * 8.
        reach = min(reach, max(0., float(action.get("reach", reach))))
        start = 52 + 10 * slot
        for key, item in entities.items():
            if key not in ENTITY_IDS:
                continue
            offset = np.asarray(_target_body(item)[0]) - origin
            depth = float(offset @ direction)
            miss = hypot(*(offset - depth * direction))
            context[INDEX[key], start:start + 10] = (
                1., effort, depth / 12, miss / 4, *(offset / 16), *direction,
            )
            context[INDEX[key], 80 + slot] = reach / 16

    def _fire_context(self, frame, key, item, context, state, bits):
        actor = item
        if key in self.fire_aims:
            field, direction = self.fire_aims[key]
            actor = {**item, field: direction}
            actor.pop("fire_aim" if field == "fire_direction" else "fire_direction", None)
        start, heading = _fire_axis(frame, actor)
        airborne = key.startswith("crow")
        reach = max(0., actor.get("fire_reach", 20. if airborne else 13.))
        cache_key = (*start, *heading, reach)
        previous_key, length = self.fire_geometry.get(key, (None, 0.))
        if previous_key != cache_key:
            length = _ground_limit(self.initial, start, heading, reach)
            self.fire_geometry[key] = (cache_key, length)
        end = np.asarray(start) + np.asarray(heading) * length
        j = INDEX[key]
        k = INDEX[f"fire-{key}"]
        features = [*(np.asarray(start) / 32), *(np.asarray(heading) * length / 16),
                    *(np.asarray(heading) * reach / 16), actor.get("fire_radius", .9 if airborne else .72) / 2,
                    actor.get("fire_effort", 1.45 if airborne else 1.75) / 2]
        context[k, 34:45] = features
        context[k, 45:48] = (actor.get("phase_tick", 0) / 60, bits[j, ALIVE], PHASES.index(
            actor.get("phase", "idle")) / 5)
        context[j, 34:45] = features
        context[j, 45:48] = [actor.get("fire_charge_ticks", 36) / 60,
                              actor.get("fire_duration_ticks", 72) / 60, actor.get("fire_cooldown_ticks", 48) / 60]
        for name in (*PINES, "han-li"):
            target = frame["entities"].get(name)
            if target is None:
                continue
            point = _target_body(target)[0]
            distance = _point_distance_squared(start, end, point) ** .5
            context[INDEX[name], 72 + BEASTS.index(key) * 2:74 + BEASTS.index(key) * 2] = (
                distance / 6, bits[k, ACTIVE] * features[-1],
            )

    def targets(self, inputs, before, after, events):
        state, bits, phase, _ = self.encode(after)
        reference = inputs["state"].copy()
        reference[FIRE, :11] = inputs["context"][FIRE, 34:45]
        for tree in PINES:
            index = INDEX[f"smoke-{tree}"]
            if not inputs["bits"][index, ACTIVE]:
                reference[index, :3] = inputs["state"][INDEX[tree], :3]
        delta = (state - reference) / STEPS
        mask = np.zeros_like(delta)
        mask[:len(ENTITY_IDS)] = bits[:len(ENTITY_IDS), ACTIVE, None]
        mask[len(ENTITY_IDS):FIRE.start, :8] = 1
        mask[FIRE, :11] = bits[FIRE, ACTIVE, None]
        mask[SMOKE, :5] = bits[SMOKE, ACTIVE, None]
        labels = np.zeros((len(NODES), len(EVENT)), np.float32)
        event_mask = np.zeros_like(labels)
        context = inputs["context"]
        for spell, base in zip(CAST, (52, 62), strict=True):
            event_mask[:len(ENTITY_IDS), EVENT[spell]] = context[:len(ENTITY_IDS), base]
            event_mask[:len(ENTITY_IDS), EVENT[spell + "_interrupt"]] = context[:len(ENTITY_IDS), base]
        for kind in ("summon_arrival", "summon_rejected"):
            event_mask[:len(ENTITY_IDS), EVENT[kind]] = context[:len(ENTITY_IDS), 29]
        event_mask[INDEX["mo-jiao"], EVENT["mo_jiao_encounter"]] = inputs["bits"][INDEX["mo-jiao"], ALIVE]
        event_mask[len(ENTITY_IDS):FIRE.start, EVENT["weather_lightning"]] = context[len(ENTITY_IDS):FIRE.start, 28] == 0
        arrival = np.zeros((len(NODES), 3), np.float32)
        damage = np.zeros((len(NODES), len(CAST)), np.float32)
        death = np.zeros(len(NODES), np.int32)
        route = context[:, 82]
        target_speed = context[:, 3] * 48
        traveled = np.sum((state[:, :3] - inputs["state"][:, :3]) * 32 * context[:, :3], axis=-1) * 24
        route_fraction = np.clip(traveled / np.maximum(target_speed, .01), 0, 1)
        # 近终点的未走满一步由积分器截断，路速标签只用有足够余量的步骤。
        route_mask = route * (context[:, 6] * 8 >= target_speed / 24 + .02) * bits[:, ALIVE]
        beast_advance = np.zeros(len(NODES), np.float32)
        beast_mask = np.zeros(len(NODES), np.float32)
        for key in BEASTS:
            j = INDEX[key]
            old = PHASES[inputs["phase"][j]]
            if old in BEAST_SUCCESSOR and bits[j, ALIVE]:
                new = PHASES[phase[j]]
                beast_mask[j] = new in (old, BEAST_SUCCESSOR[old])
                beast_advance[j] = new == BEAST_SUCCESSOR[old]
        for event in events:
            kind = event["kind"]
            details = event["details"]
            target = details.get("target_id", details.get("target"))
            if kind == "entity_death" and target in INDEX:
                death[INDEX[target]] = (DEATH_ENCOUNTER if details.get("death_cause") == "encounter"
                                        else DEATH_ORDINARY)
            if kind == "spell_hit" and target in ENTITY_IDS and details.get("spell") in CAST:
                spell = details["spell"]
                labels[INDEX[target], EVENT[spell]] = 1
                labels[INDEX[target], EVENT[spell + "_interrupt"]] = details.get("interrupted", False)
                damage[INDEX[target], CAST.index(spell)] = details.get("damage", 0.)
            elif kind in ("summon_arrival", "summon_rejected", "mo_jiao_encounter") and target in INDEX:
                labels[INDEX[target], EVENT[kind]] = 1
                if kind == "summon_arrival":
                    j = INDEX[target]
                    arrival[j] = (state[j, :3] - inputs["state"][0, :3]) * 16
                    mask[j, :3] = 0
            elif kind == "weather_lightning" and details.get("region_id") in REGIONS:
                labels[INDEX[details["region_id"]], EVENT[kind]] = 1
        return {"delta": delta, "delta_mask": mask, "next_bits": bits, "next_phase": phase,
                "events": labels, "event_mask": event_mask, "arrival": arrival, "damage": damage,
                "death": death, "route_fraction": route_fraction, "route_mask": route_mask,
                "beast_advance": beast_advance, "beast_mask": beast_mask}
