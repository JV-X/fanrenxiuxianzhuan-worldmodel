"""D 簇的生态意图特征、参考轨迹和运行适配。"""

from math import cos, hypot, pi, prod, sin
from random import Random

import numpy as np

from worldmodel.ml.m2_candidate_trace import CandidateTrace
from worldmodel.schema.cultivation_ledger import CultivationLedger
from worldmodel.schema.cultivation_practice import mana_capacity
from worldmodel.schema.units import CHUNK_SIZE_M, TICK_RATE, chunk_at
from worldmodel.schema.world_state import Entity, WorldKey, WorldState, ZERO_VECTOR
from worldmodel.sim.geometry import subtract
from worldmodel.sim.m2_ecology import Ecology, EcologyDecision, SensedSignal, _reference_sense
from worldmodel.sim.m2_runtime import CultivationRuntime
from worldmodel.sim.m2_society import Society


D_RECIPE_ID = "ecology-four-senses-witness-and-legal-intents-v2"
D_INTENTS = ("patrol", "turn", "track", "follow", "drink", "eat", "rest", "flee", "pursue", "strike", "cast")
_CHANNELS = ("hearing", "smell", "spirit")
_SIGNALS = ("vision", *_CHANNELS, "witness")
D_TARGETS = (*D_INTENTS, *(f"{channel}_strength" for channel in _SIGNALS))
_INTENT_FEATURES = (
    "health", "hunger", "thirst", "injury", "poison", "cold", "size", "speed", "realm", "mana",
    "cooldown", "predator", "ambient_light", "alert", "malice", "scent_memory", "vision_count", "vision_strength",
    *(f"{channel}_{field}" for channel in _CHANNELS for field in ("strength", "bearing_x", "bearing_y", "bearing_z")),
    *(f"previous_{kind}" for kind in D_INTENTS),
    *(f"can_{kind}" for kind in D_INTENTS),
    *(f"{kind}_{field}" for kind in D_INTENTS if kind != "patrol"
      for field in ("range", "bearing_x", "bearing_y", "bearing_z", "visible_strength", "spirit_strength")),
)
_SENSORY_FEATURES = ("signal_distance", "signal_radius", "signal_emission", "signal_transmission",
                     "signal_obscuration", "signal_direction_bias", "signal_threshold",
                     "signal_bearing_x", "signal_bearing_y", "signal_bearing_z")
D_FEATURES = ("task_intent", *(f"task_{name}" for name in _SIGNALS), *_INTENT_FEATURES, *_SENSORY_FEATURES)
D_SOURCES = ("ml/m2_ecology_candidate.py", "sim/m2_ecology.py", "sim/m2_retreat.py", "sim/geometry.py",
             "sim/cultivation_environment.py", "sim/stage_a_environment.py", "schema/cultivation_practice.py",
             "sim/m2_relics.py", "sim/m2_runtime.py", "sim/m2_society.py", "schema/cultivation_ledger.py",
             "schema/units.py", "schema/world_state.py")


def ecology_features(decision: EcologyDecision) -> list[float]:
    """仅编码当步感知和合法动作条件。不读参考选择、身份字符串或世界绝对坐标。"""
    actor, perception, options = decision.actor, decision.perception, decision.options
    identified = {clue["identity"]: clue["strength"] for clue in perception["spirit"] if "identity" in clue}
    vision = perception["vision"]
    mana_cap = mana_capacity(actor.realm)
    result = [actor.health / 100., actor.hunger, actor.thirst, actor.injury, actor.poison, actor.frozen,
              actor.size / 64., actor.speed / 64., actor.realm / 4., actor.mana / mana_cap if mana_cap else 0.,
              min(actor.cooldown, TICK_RATE * 4) / TICK_RATE, float(actor.predator), decision.light,
              float(decision.tick < actor.alert_until), actor.malice_alert,
              max(0., min(2., (actor.tracking_until - decision.tick) / TICK_RATE)),
              min(len(vision), 32) / 32., max(vision.values(), default=0.)]
    for channel in _CHANNELS:
        clues = perception[channel]
        result.extend((clues[0]["strength"], *clues[0]["direction"]) if clues else (0., *ZERO_VECTOR))
    result.extend(float(actor.intent.kind == kind) for kind in D_INTENTS)
    result.extend(float(kind in options) for kind in D_INTENTS)
    for kind in D_INTENTS[1:]:
        option = options.get(kind)
        if option is None:
            result.extend((0., *ZERO_VECTOR, 0., 0.))
            continue
        other = decision.creatures.get(option.target)
        if kind == "turn":
            toward = option.position
            distance, direction = 0., toward
        elif other is not None or option.position is not None:
            position = other.position if other is not None else option.position
            toward = subtract(position, actor.position)
            distance = hypot(*toward)
            direction = tuple(value / distance for value in toward) if distance else ZERO_VECTOR
        else:
            distance, direction = 0., ZERO_VECTOR
        result.extend((min(distance, 256.) / 32., *direction,
                       vision.get(option.target, 0.), identified.get(option.target, 0.)))
    return [1., *([0.] * len(_SIGNALS)), *result, *([0.] * len(_SENSORY_FEATURES))]


def sensory_features(sample: SensedSignal) -> list[float]:
    return [0., *(float(sample.channel == name) for name in _SIGNALS), *([0.] * len(_INTENT_FEATURES)),
            min(sample.distance, 256.) / 32., sample.range_m / 32., sample.emission,
            sample.transmission * prod(sample.further_transmissions),
            sample.obscuration, sample.direction_bias, sample.threshold, *sample.direction]


def ecology_output_mask(features):
    """在联合训练时只对该行实际观测的任务目标计算损失。"""
    data = np.asarray(features)
    if data.ndim != 2 or data.shape[1] != len(D_FEATURES):
        raise ValueError("D 样本特征维度不匹配")
    tasks = data[:, :1 + len(_SIGNALS)]
    selected = tasks == 1.
    if np.any(~(selected | (tasks == 0.))) or not np.all(selected.sum(axis=1) == 1):
        raise ValueError("D 样本每行须对应一个已知任务")
    return np.concatenate((np.broadcast_to(selected[:, :1], (len(selected), len(D_INTENTS))), selected[:, 1:]), axis=1)


class EcologyCandidate:
    """使用实际 D 权重选定合法意图。世界规则按选定意图结算运动、耗费、伤亡和流水。"""

    def __init__(self, trace: CandidateTrace):
        config = trace.summary(sample_limit=0)["checkpoints"].get("D", {}).get("config", {})
        if (config.get("inputs"), config.get("outputs")) != (len(D_FEATURES), len(D_TARGETS)):
            raise ValueError(f"D 候选须加载 {len(D_FEATURES)} 输入、{len(D_TARGETS)} 输出的生态权重")
        self._trace = trace

    def select(self, decision: EcologyDecision) -> str:
        features = np.asarray([ecology_features(decision)], dtype=np.float32)
        scores = self._trace.predict("D", features, tick=decision.tick)
        if scores.shape != (1, len(D_TARGETS)) or not np.isfinite(scores).all():
            raise ValueError("D 候选的生态意图输出无效")
        best = max((index for index, kind in enumerate(D_INTENTS) if kind in decision.options),
                   key=lambda index: scores[0, index])
        return D_INTENTS[best]

    def sense(self, tick: int, samples: list[SensedSignal]) -> list[float]:
        features = np.asarray([sensory_features(sample) for sample in samples], dtype=np.float32)
        outputs = self._trace.predict("D", features, tick=tick)
        if outputs.shape != (len(samples), len(D_TARGETS)) or not np.isfinite(outputs).all():
            raise ValueError("D 候选的生态感知输出无效")
        values = []
        for sample, output in zip(samples, outputs, strict=True):
            # 感知不能强过物理通道本身发送的信号，保留全遮挡和密封边界。
            cap = sample.emission * sample.transmission * prod(sample.further_transmissions) * (1 - sample.obscuration)
            if sample.channel == "smell":
                cap = sample.emission * (1 + sample.direction_bias)
            index = len(D_INTENTS) + _SIGNALS.index(sample.channel)
            values.append(float(np.clip(output[index], 0., min(1., cap))))
        return values

    def bind(self, ecology: Ecology) -> None:
        ecology.select_intent = self.select
        ecology.sense_signals = self.sense

    def bind_society(self, society: Society) -> None:
        society.sense_signals = self.sense

    def bind_runtime(self, runtime: CultivationRuntime) -> None:
        if ecology := runtime.components.get("ecology"):
            self.bind(ecology)
        if society := runtime.components.get("society"):
            self.bind_society(society)


def ecology_probe_key(point):
    return chunk_at(point[0], point[2])


def ecology_configuration(split: str, seed: int) -> tuple[str, dict]:
    """两种朝向、地貌和可见性组合分别留给训练区及开发区。"""
    random = Random(seed)
    is_training = split == "training"
    layout = "m2-ecology-dry-woodland-training" if is_training else "m2-ecology-foggy-crossing-development"
    first_x = random.randrange(-160, -90) if is_training else random.randrange(110, 180)
    first_z = random.randrange(90, 170) if is_training else random.randrange(-180, -110)
    episodes = []
    for index, scene in enumerate(("combat", "predation", "needs", "nest", "tracking", "formation", "witness")):
        origin_x = (first_x + 3 * index) * CHUNK_SIZE_M + (48. if is_training else 124.)
        origin_z = (first_z + 2 * index) * CHUNK_SIZE_M + random.uniform(36., 83.)
        angle = random.uniform(-pi, pi) if is_training else random.uniform(-pi / 3., pi / 3.)
        x_axis, z_axis = cos(angle), sin(angle)

        def point(forward=0., across=0., height=1.):
            return [origin_x + forward * x_axis - across * z_axis, height,
                    origin_z + forward * z_axis + across * x_axis]

        heading = [x_axis, 0., z_axis]
        actor = {"id": "m2:d-rover", "position": point(), "heading": heading,
                 "speed": random.uniform(.6, 5.), "injury": random.uniform(0., .3), "vision_angle": random.uniform(80., 220.)}
        creatures, resources, signals, blocks, formations = [actor], [], [], [], {}
        light, smoke = random.uniform(.7, 1.), random.uniform(0., .12 if is_training else .26)
        if scene == "combat":
            distance = random.choice((random.uniform(.7, 1.6), random.uniform(2., 11.), random.uniform(10., 22.)))
            health = random.choice((random.uniform(12., 28.), random.uniform(50., 100.)))
            actor.update(realm=2, mana=random.choice((4., 65.)), health=health, faction="north",
                         cooldown=random.choice((0, 0, random.randrange(4, 10))))
            foe = {"id": "m2:d-rival", "position": point(distance, random.uniform(-.4, .4)), "faction": "south",
                   "speed": random.uniform(.0, 4.), "realm": 1, "mana": random.uniform(5., 22.),
                   "resistance": random.uniform(.02, .95), "concealment": random.uniform(.0, .8),
                   "heading": [-x_axis, 0., -z_axis]}
            creatures.append(foe)
            if distance > 4. and random.random() < .4:
                blocks.append({"id": "d-ridge", "pos": point(distance / 2), "half": [.8, 1.5, 1.6]})
        elif scene == "predation":
            actor.update(predator=True, hunger=random.uniform(.55, .95), size=random.uniform(1.4, 3.))
            creatures.append({"id": "m2:d-prey", "position": point(random.uniform(.85, 8.)), "heading": [-x_axis, 0., -z_axis],
                              "speed": random.uniform(0., 4.), "size": random.uniform(.45, 2.2), "scent": .8})
        elif scene == "needs":
            actor.update(hunger=random.uniform(.5, .95), thirst=random.uniform(.5, .95))
            resources.extend({"id": f"d-{kind}", "kind": kind, "position": point(forward, across),
                              "stock": random.choice((0., random.uniform(.1, 1.5)))}
                             for kind, forward, across in (("water", 3., -2.), ("food", 2., 4.)))
        elif scene == "nest":
            light = random.uniform(.06, .2)
            resources.append({"id": "d-nest", "kind": "nest", "position": point(2., 3.), "capacity": random.choice((1, 2))})
            # 同一巢穴可能已有伙伴占用。部分种子有群首带领，部分独行。
            group = random.choice(("d-night-herd", None))
            actor["group"] = group
            creatures.append({"id": "m2:d-leader", "position": point(2., 3.), "group": group,
                              "speed": random.uniform(0., 1.), "intent": {"kind": "rest", "target": "d-nest"}})
        elif scene == "tracking":
            actor["hunger"] = random.uniform(.61, .91)
            signals.extend(({"id": "d-scent", "kind": "scent", "position": point(8., 2.), "strength": .8,
                             "sealed": random.choice((True, False)), "end_tick": random.randrange(4, 10)},
                            {"id": "d-bark", "kind": "sound", "position": point(-1., 5.), "strength": .7,
                             "start_tick": 5, "end_tick": 6}))
        elif scene == "formation":
            actor.update(realm=2, mana=40., faction="north", speed=random.uniform(3., 6.))
            foe = {"id": "m2:d-rival", "position": point(9., 0.), "faction": "south", "realm": 1,
                   "heading": [-x_axis, 0., -z_axis], "speed": random.uniform(3., 6.),
                   "sound": .85, "scent": .8}
            creatures.append(foe)
            ranges = {"physical": .15 if is_training else .65, "visible": .2 if is_training else .75,
                      "spirit": .75 if is_training else .35}
            formations["m2:d-formation"] = {"position": point(4., 0.), "half": [1., 2., 1.],
                                              "channels": ranges, "energy": 20, "active": True, "illusion": True}
            smoke = .15 if is_training else .52
        else:
            creatures.clear()
            blocks.extend(({"id": "m2:scout", "pos": point(), "half": [.3, .85, .3]},
                           {"id": "m2:rival", "pos": point(random.uniform(2., 31.)), "half": [.3, .85, .3]}))
            if random.random() < .4:
                blocks.append({"id": "screen", "pos": point(1., 1.), "half": [.4, 1.5, 1.5]})
        positions = [item["position"] for rows in (creatures, resources, signals) for item in rows]
        positions.extend(block["pos"] for block in blocks)
        positions.extend(formation["position"] for formation in formations.values())
        episodes.append({"creatures": creatures, "resources": resources, "signals": signals, "blocks": blocks,
                         "formations": formations, "witness": scene == "witness",
                         "light": light, "smoke": smoke, "wind": [random.uniform(-6., 6.), 0., random.uniform(-6., 6.)],
                         "positions": positions, "ticks": random.randrange(7, 13)})
    return layout, {"episodes": episodes, "positions": [point for episode in episodes for point in episode["positions"]]}


def ecology_frames(key: WorldKey, configuration: dict) -> list[dict]:
    result = []
    for episode in configuration["episodes"]:
        world = WorldState(key, flat_ground=0.)
        for x, _, z in episode["positions"]:
            chunk = world.chunk(chunk_at(x, z))
            chunk.light.fill(episode["light"])
            chunk.smoke.fill(episode["smoke"])
            chunk.wind[:] = episode["wind"]
        for block in episode["blocks"]:
            world.add(Entity(block["id"], "rock", tuple(block["pos"]), half=tuple(block["half"]), static=True))
        if episode["formations"]:
            world.cultivation_runtime = CultivationRuntime.from_dict(world, {"relics": {"formations": episode["formations"]}})
        ecology = Ecology.from_dict({key: episode[key] for key in ("creatures", "resources", "signals")})

        def observe(decision: EcologyDecision) -> str:
            selected = next(iter(decision.options))
            result.append({"tick": decision.tick, "features": ecology_features(decision),
                           "targets": [float(kind == selected) for kind in D_TARGETS]})
            return selected

        def sense(tick, samples):
            strengths = [_reference_sense(sample) for sample in samples]
            for sample, strength in zip(samples, strengths, strict=True):
                result.append({"tick": tick, "features": sensory_features(sample),
                               "targets": [strength if target == f"{sample.channel}_strength" else 0.
                                           for target in D_TARGETS]})
            return strengths

        ecology.select_intent = observe
        ecology.sense_signals = sense
        if episode["witness"]:
            society = Society.from_dict({"actors": {"m2:scout": {"faction": "tiannan"}, "m2:rival": {"faction": "mulan"}}})
            society.sense_signals = sense
            action = {"kind": "report_hostility", "witness": "m2:scout", "target": "m2:rival"}
            ledger = CultivationLedger()
        for tick in range(1, episode["ticks"] + 1):
            world.tick = tick
            if tick == 5 and episode["formations"]:
                world.cultivation_runtime.components["relics"].formations["m2:d-formation"]["active"] = False
                for chunk in world.chunks.values():
                    chunk.smoke *= .6
                    chunk.wind[:] *= -1.
            ecology.step(world)
            if episode["witness"]:
                society.apply(world, ledger, action)
    return result
