"""从监督拟合剑气与引雷的连续响应，用共享几何确定触达候选。"""

from collections import defaultdict
from math import dist, isfinite

import numpy as np

from stage2.actions import _ground_limit, _ray_entry, _target_body, _unit, _vector
from stage2.dataset import EFFORT
from stage2.layouts import MAX_PINE_HEAT
from .fire_features import BEAST_KINDS
from .world_thermal import _Fit


def _effort(action):
    amount = action.get("effort", 0.65)
    value = EFFORT.get(amount, 0.0) if isinstance(amount, str) else float(amount)
    return min(1.0, max(0.0, value)) if isfinite(value) else 0.0


def _ray(world, action):
    caster = world["entities"].get(action.get("caster", "han-li"))
    requested = action.get("target", action.get("aim_id"))
    target = world["entities"].get(requested)
    if not caster or not caster["alive"]:
        return None, None, "caster_invalid"
    if requested is not None and (not target or not target["alive"] or not target.get("present", True)):
        return None, None, "target_invalid"
    x, y, z = caster["position"]
    origin = (x, y + 0.42, z)
    direction = _vector(action.get("direction", action.get("aim_ray")))
    if direction is None:
        aim = _vector(action.get("aim"))
        if aim is None and target is not None:
            aim = _target_body(target)[0]
        if aim is not None:
            direction = tuple(a - b for a, b in zip(aim, origin, strict=True))
    heading = _unit(direction) if direction is not None else None
    return origin, heading, None if heading is not None else "empty_aim"


def _first_candidate(world, action, origin, heading):
    bonus = 0.38 if action["spell"] == "lightning" else 0.0
    caster = action.get("caster", "han-li")
    candidates = []
    for key, entity in world["entities"].items():
        if key == caster or not entity["alive"] or not entity.get("present", True):
            continue
        entry = _ray_entry(origin, heading, entity, bonus)
        if entry is not None:
            candidates.append((entry, key))
    return min(candidates, default=(float("inf"), None))


class SpellFit:
    def __init__(self):
        self.damage = {name: _Fit(2) for name in ("sword_qi", "lightning")}
        self.interrupt = defaultdict(lambda: [[], []])
        self.reach = defaultdict(list)
        self.pine_heat = _Fit(1)

    def observe(self, before, after, actions, events):
        casts = [row for row in actions if row["kind"] == "cast"]
        endings = [row for row in events if row["kind"] in {"spell_hit", "spell_miss"}]
        if len(casts) != 1 or len(endings) != 1:
            return
        action, event = casts[0], endings[0]
        spell = action["spell"]
        if spell not in self.damage:
            return
        details = event["details"]
        effort = details["effort"]
        origin, heading, issue = _ray(before, action)
        if issue is None and "reach" not in action:
            distance, _ = _first_candidate(before, action, origin, heading)
            if distance < float("inf") and details.get("reason") in (None, "out_of_range"):
                self.reach[spell].append((effort, distance, event["kind"] == "spell_hit"))
        if event["kind"] != "spell_hit":
            return
        key = details["target"]
        old = before["entities"][key]
        if old["kind"] == "pine":
            if spell == "lightning":
                # 取无狐火干扰的样本，补偿下一世界步的被动散热。
                new = after["entities"][key]
                if new["fire_exposure"] == 0 and new["heat"] < MAX_PINE_HEAT and new["heat"] > 0:
                    heat = new["heat"] - old["heat"] + (0.42 + 0.47 * new["moisture"]) / 24
                    self.pine_heat.add([effort * (1 - old["moisture"])], heat)
            return
        damage = details["damage"]
        if old["injury"] + damage < 1:
            self.damage[spell].add([effort, effort * old["injury"]], damage)
        if old["kind"] in BEAST_KINDS and old["phase"] in {"charging", "casting"}:
            self.interrupt[old["phase"]][int(details["interrupted"])].append((damage, old["injury"]))

    def finish(self):
        damage = {name: fit.estimate() for name, fit in self.damage.items()}
        reach = {}
        for spell, nominal in (("sword_qi", [12, 8]), ("lightning", [22, 12])):
            rows = self.reach[spell]
            if not rows:
                reach[spell] = nominal
                continue
            effort, distance, hit = np.array(rows).T
            # 标称量程作为先验，有限采样优先保留最接近先验且错分最少的边界。
            offsets = np.linspace(-0.75, 0.75, 31)
            reach[spell] = min(([nominal[0] + a, nominal[1] + b] for a in offsets for b in offsets),
                               key=lambda line: (np.count_nonzero((line[0] + line[1] * effort >= distance) != hit),
                                                 abs(line[0] - nominal[0]) + abs(line[1] - nominal[1])))
        interrupt = {}
        for stage, default in (("charging", 0.105), ("casting", 0.235)):
            no, yes = self.interrupt[stage]
            if no and yes:
                absent, present = np.array(no), np.array(yes)
                candidates = np.linspace(0.04, 0.24, 101)
                low = np.max(absent[:, :1] + absent[:, 1:] * candidates, axis=0)
                high = np.min(present[:, :1] + present[:, 1:] * candidates, axis=0)
                feasible = np.flatnonzero(low < high)
                if len(feasible):
                    index = min(feasible, key=lambda i: abs(candidates[i] - 0.14))
                    slope = candidates[index]
                    threshold = default if low[index] < default <= high[index] else (low[index] + high[index]) / 2
                    interrupt[stage] = [float(threshold), float(slope)]
                    continue
            interrupt[stage] = [default, 0.14]
        return {"damage": damage, "reach": reach, "interrupt": interrupt,
                "pine_heat": self.pine_heat.estimate()[0],
                "samples": {name: fit.count for name, fit in self.damage.items()}
                | {"pine_heat": self.pine_heat.count, "reach": {name: len(records) for name, records in self.reach.items()},
                   "interrupt": {key: [len(no), len(yes)] for key, (no, yes) in self.interrupt.items()}}}


def cast_spell(weights, world, action, tick, emit, thermal):
    caster = action.get("caster", "han-li")
    requested = action.get("target", action.get("aim_id"))
    spell = action["spell"]
    effort = _effort(action)
    details = {"action_id": action.get("action_id"), "spell": spell, "requested_target": requested, "effort": effort}
    emit(tick, "spell_cast", [caster], **details)
    origin, heading, miss = _ray(world, action)
    if spell not in weights["reach"]:
        miss = miss or "invalid_spell"
    if not effort:
        miss = miss or "no_effort"
    if miss is None:
        base, gain = weights["reach"][spell]
        reach = min(base + effort * gain, float(action.get("reach", "inf")))
        distance, key = _first_candidate(world, action, origin, heading)
        if distance > reach:
            miss = "out_of_range" if requested and dist(origin, _target_body(world["entities"][requested])[0]) > reach else "no_contact"
        elif _ground_limit(world, origin, heading, distance) < distance:
            miss = "occluded"
    if miss is not None:
        emit(tick, "spell_miss", [caster], **details, target=None, reason=miss)
        return None
    target = world["entities"][key]
    initial_injury = target["injury"]
    base, slope = weights["damage"][spell]
    harm = (base + slope * initial_injury) * effort
    interrupted = False
    if target["kind"] == "pine":
        harm = 0
    elif target["kind"] in BEAST_KINDS and target["phase"] in weights["interrupt"]:
        boundary, gain = weights["interrupt"][target["phase"]]
        interrupted = harm + gain * initial_injury >= boundary
    target["injury"] = min(1.0, initial_injury + max(0, harm))
    position = [a + b * distance for a, b in zip(origin, heading, strict=True)]
    emit(tick, "spell_hit", [caster, key], **details, target=key, damage=target["injury"] - initial_injury,
         interrupted=interrupted, position=position)
    if target["injury"] >= 1 and target["kind"] != "pine":
        target.update(alive=False, phase="dead", velocity=[0.0] * 3, death_tick=tick, death_cause="ordinary")
        emit(tick, "entity_death", [key], target_id=key, death_tick=tick, death_cause="ordinary")
        return key
    if interrupted:
        target.update(phase="recovering", phase_tick=0, phase_started_tick=tick, velocity=[0.0] * 3)
        emit(tick, "beast_phase", [key], target=key, phase="recovering", started_tick=tick)
        return key
    if target["kind"] == "pine" and spell == "lightning":
        moisture = target["moisture"]
        target["heat"] = min(MAX_PINE_HEAT, target["heat"] + weights["pine_heat"] * effort * (1 - moisture))
        base, slope = thermal["ignition"]
        if not target["burning"] and target["heat"] >= base + slope * moisture:
            target.update(burning=True, fire=thermal["ignition_strength"], scorched=True)
            emit(tick, "pine_ignited", [key], target=key, at_tick=tick)
    return None
