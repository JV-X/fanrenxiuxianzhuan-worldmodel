"""在学习感知与行动偏好时保持修仙生态的确定门槛。"""

from math import dist

from worldmodel.ml.m2_ecology_candidate import EcologyCandidate
from worldmodel.sim.m2_ecology import _CONTACT_RANGE, _reference_sense


class ReleaseEcology(EcologyCandidate):
    def sense(self, tick, samples):
        strengths = [_reference_sense(sample) for sample in samples]
        # 听觉的距离衰减和神识的逐层透过按规则给出可复查的强度。
        learned = [index for index, sample in enumerate(samples)
                   if sample.channel not in {"hearing", "spirit"} and sample.threshold < strengths[index] < 1.]
        if learned:
            estimates = super().sense(tick, [samples[index] for index in learned])
            for index, estimate in zip(learned, estimates, strict=True):
                # 遮挡、传播和阈值先决定能否察觉，模型微调能察觉的连续强度。
                if estimate > samples[index].threshold:
                    strengths[index] = min(estimate, strengths[index])
        return strengths

    def select(self, decision):
        first = next(iter(decision.options))
        if len(decision.options) == 1:
            return first
        if first in {"flee", "strike", "cast", "pursue"} or (first == "turn" and "pursue" in decision.options):
            # 交战意图已经按威胁、施法距离、灵力和抗性选出，依照其结算次序处理。
            return first
        if (first in {"eat", "drink"}
                and dist(decision.actor.position, decision.options[first].position) <= _CONTACT_RANGE):
            # 已经够得着的食物和水交由同一步的库存顺序结算。
            return first
        return super().select(decision)
