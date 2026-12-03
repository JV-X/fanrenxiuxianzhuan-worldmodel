"""用相遇与召唤监督拟合结构化的剧情输出。"""

from collections import Counter, defaultdict

from .world_events import (
    DEATH_ENCOUNTER, DEATH_NONE, DEATH_ORDINARY, SUMMON_ARRIVAL, SUMMON_DEAD, SUMMON_NO_CASTER, SUMMON_UNKNOWN,
)


class StoryFit:
    def __init__(self):
        self.summon = defaultdict(Counter)
        self.gaps = {"death": [[], []], "veil": [[], []]}

    def observe(self, features, labels):
        for row, label in zip(features["summon"], labels["summon"], strict=True):
            key = "".join(str(int(value)) for value in row)
            self.summon[key][int(label)] += 1
        for key, positive in (("death", labels["death"] == DEATH_ENCOUNTER), ("veil", labels["veil"] == 1)):
            eligible, gap = features[key][:2]
            if eligible and not (key == "death" and labels["death"] == DEATH_ORDINARY):
                self.gaps[key][int(positive)].append(float(gap))

    def finish(self):
        weights = {"summon": {key: values.most_common(1)[0][0] for key, values in self.summon.items()}}
        for key, (negative, positive) in self.gaps.items():
            lower, upper = min(negative, default=1.001), max(positive, default=0.999)
            weights[key] = 1.0 if upper <= 1 < lower else (lower + upper) / 2
        weights["samples"] = {"summon": sum(sum(values.values()) for values in self.summon.values()),
                              **{key: [len(labels) for labels in data] for key, data in self.gaps.items()}}
        return weights


def summon_predictions(weights, features):
    result = []
    for row in features["summon"]:
        key = "".join(str(int(value)) for value in row)
        if key in weights["summon"]:
            result.append(weights["summon"][key])
            continue
        # 未被校准样本覆盖的输入，按召唤协议返回拒绝原因或安排缺席角色到场。
        supported, _, dead, caster_alive = row
        if not supported:
            result.append(SUMMON_UNKNOWN)
        elif dead:
            result.append(SUMMON_DEAD)
        elif not caster_alive:
            result.append(SUMMON_NO_CASTER)
        else:
            result.append(SUMMON_ARRIVAL)
    return result


def encounter_predictions(weights, features):
    death = features["death"]
    veil = features["veil"]
    cause = DEATH_ENCOUNTER if death[0] and death[1] <= weights["death"] else DEATH_NONE
    return {"death": cause, "veil": int(bool(veil[0]) and veil[1] <= weights["veil"])}
