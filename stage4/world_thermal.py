"""拟合火流接触后的人体伤势及松木的热、湿和燃烧。"""

from math import hypot, sqrt

import numpy as np

from stage2.actions import _point_distance_squared, _segment_distance_squared
from stage2.layouts import MAX_PINE_HEAT
from stage2.simulator import TICK_RATE


def _limit(value, high=1.0):
    return min(high, max(0.0, value))


def _wet_features(weather):
    rain = weather["rain"]
    if rain > 0:
        return [rain, 0, 0, 0]
    return [0, 1, weather["light"], hypot(*weather["wind"])]


def _heat_features(exposure, moisture):
    return [exposure * (1 - moisture), float(exposure > 0), float(exposure == 0), moisture]


def _burn_features(exposure, moisture):
    return [exposure * (1 - moisture), moisture, 1]


class _Fit:
    def __init__(self, dimensions):
        self.gram = np.zeros((dimensions, dimensions))
        self.product = np.zeros(dimensions)
        self.count = 0

    def add(self, features, response):
        self.gram += np.outer(features, features)
        self.product += np.asarray(features) * response
        self.count += 1

    def estimate(self):
        return (np.linalg.pinv(self.gram) @ self.product).tolist()


class ThermalFit:
    def __init__(self):
        self.player = _Fit(2)
        self.wet = _Fit(4)
        self.heat = _Fit(4)
        self.burn = _Fit(3)
        self.ignition = [[], []]
        self.ignition_strength = []

    def observe(self, before, after, events):
        actors = before["entities"]
        for key, current in after["entities"].items():
            old = actors[key]
            exposure = current.get("fire_exposure", 0)
            if key == "han-li":
                cast_damage = sum(event["details"]["damage"] for event in events if event["kind"] == "spell_hit"
                                  and event["details"]["target"] == key)
                if current["alive"] and old["alive"] and 0 < current["injury"] < 1:
                    self.player.add([exposure, float(exposure == 0)],
                                    (current["injury"] - old["injury"] - cast_damage) * TICK_RATE)
            if current["kind"] != "pine":
                continue
            weather = after["weather"][old["region"]]
            moisture = current["moisture"]
            if 0 < moisture < 1:
                self.wet.add(_wet_features(weather), (moisture - old["moisture"]) * TICK_RATE)
            heat = current["heat"]
            active_lightning = any(event["kind"] == "spell_hit" and event["details"]["spell"] == "lightning"
                                   and event["details"]["target"] == key for event in events)
            if not active_lightning and 0 < heat < MAX_PINE_HEAT:
                self.heat.add(_heat_features(exposure, moisture), (heat - old["heat"]) * TICK_RATE)
            if old["burning"] and 0 < current["fire"] < 1:
                self.burn.add(_burn_features(exposure, moisture), (current["fire"] - old["fire"]) * TICK_RATE)
            if not active_lightning and not old["burning"] and (current["burning"] or heat > 0.65):
                self.ignition[int(current["burning"])].append((moisture, heat))
                if current["burning"]:
                    self.ignition_strength.append(current["fire"])

    def finish(self):
        down, up = self.ignition
        boundary = [0.95, 1.0]
        if down and up:
            negative, positive = np.array(down), np.array(up)
            options = np.arange(0.65, 1.35, 0.005)
            floors = np.max(negative[:, 1, None] - negative[:, 0, None] * options, axis=0)
            ceilings = np.min(positive[:, 1, None] - positive[:, 0, None] * options, axis=0)
            margins = ceilings - floors
            # 选择分离区间内最靠近一阶湿度项的边界，减少有限窗口上的过拟合。
            index = int(np.argmax(margins - 0.025 * np.abs(options - 1)))
            boundary = [float((floors[index] + ceilings[index]) / 2), float(options[index])]
        return {"player": self.player.estimate(), "wet": self.wet.estimate(), "heat": self.heat.estimate(),
                "burn": self.burn.estimate(), "ignition": boundary,
                "ignition_strength": float(np.median(self.ignition_strength)) if self.ignition_strength else 0.45,
                "samples": {key: getattr(self, key).count for key in ("player", "wet", "heat", "burn")}
                | {"ignition_positive": len(up), "ignition_negative": len(down)}}


def _dot(features, weights):
    return sum(a * b for a, b in zip(features, weights, strict=True))


def _exposure(start, end, radius, effort, *, point=None, movement=None):
    if radius <= 0 or effort <= 0:
        return 0.0
    if point is not None:
        distance_sq = _point_distance_squared(start, end, point)
    else:
        distance_sq = _segment_distance_squared(*movement, start, end)
    return effort * max(0, 1 - sqrt(distance_sq) / radius)


def apply_thermal(weights, world, player_start, streams, tick, emit, *, dt_ticks=1, skip_pines=()):
    elapsed = dt_ticks / TICK_RATE
    player = world["entities"]["han-li"]
    if player["alive"]:
        contacts = {}
        for key, stream in streams.items():
            effort = _exposure(stream["start"], stream["end"], stream["radius"], stream["effort"],
                               movement=(player_start, player["position"]))
            if effort > 0:
                contacts[key] = effort
        previous = set(player.get("active_fire_streams", ()))
        for key in sorted(contacts.keys() - previous):
            source = streams[key]["source"]
            emit(tick, "fire_contact", ["han-li", source], source=source, target="han-li",
                 stream_id=key, exposure=contacts[key])
        for key in sorted(previous - contacts.keys()):
            source = key.removeprefix("fire-")
            emit(tick, "fire_contact_ended", ["han-li", source], source=source, target="han-li", stream_id=key)
        exposure = sum(contacts.values())
        injury = _limit(player["injury"] + elapsed * _dot([exposure, float(exposure == 0)], weights["player"]))
        player.update(fire_exposure=exposure, active_fire_streams=sorted(contacts), injury=injury)
        if injury >= 1.0:
            player.update(alive=False, phase="dead", death_cause="ordinary", death_tick=tick,
                          velocity=[0.0, 0.0, 0.0])
            emit(tick, "entity_death", ["han-li"], target_id="han-li", death_cause="ordinary", death_tick=tick)

    for key, tree in world["entities"].items():
        if tree["kind"] != "pine" or not tree["alive"] or key in skip_pines:
            continue
        weather = world["weather"][tree["region"]]
        moisture = _limit(tree["moisture"] + elapsed * _dot(_wet_features(weather), weights["wet"]))
        x, y, z = tree["position"]
        exposure = sum(_exposure(line["start"], line["end"], line["radius"] + 0.48, line["effort"],
                                 point=(x, y + 1.1, z)) for line in streams.values())
        heat = _limit(tree["heat"] + elapsed * _dot(_heat_features(exposure, moisture), weights["heat"]), MAX_PINE_HEAT)
        tree.update(moisture=moisture, heat=heat, fire_exposure=exposure)
        if tree["burning"]:
            tree["fire"] = _limit(tree["fire"] + elapsed * _dot(_burn_features(exposure, moisture), weights["burn"]))
            if tree["fire"] <= 0:
                tree["burning"] = False
                emit(tick, "pine_extinguished", [key], target=key, at_tick=tick)
        elif heat >= _dot([1, moisture], weights["ignition"]):
            tree.update(burning=True, scorched=True, fire=weights["ignition_strength"])
            emit(tick, "pine_ignited", [key], target=key, at_tick=tick)
