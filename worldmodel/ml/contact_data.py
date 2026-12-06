"""从每个已核验轨迹提取阶段 C 接触过程的教师目标。"""

from collections import defaultdict
from dataclasses import dataclass

import numpy as np

from worldmodel.exams.generator import sample_world_from_dict
from worldmodel.ml.datasets import critical_weight
from worldmodel.ml.model_stage_c import ENV_DIM, STATE_DIM, contact_features, contact_state
from worldmodel.schema.protocol import StepContext, action_from_dict
from worldmodel.sim import stage_c_matter as matter


@dataclass(frozen=True)
class ContactTraces:
    environment: np.ndarray
    prior: np.ndarray
    target: np.ndarray
    steam: np.ndarray
    valid: np.ndarray
    weight: np.ndarray
    scenarios: tuple[str, ...]


def contact_traces(dataset, split):
    traces = []
    for row in dataset.rows(split, "Causal-MoE-F"):
        if row.get("threshold") and len(row["frames"]) < 12:
            continue
        by_entity = defaultdict(list)
        for offset, frame in enumerate(row["frames"]):
            frame_b = frame["stages"][1]
            world = sample_world_from_dict(frame_b["state"])
            signals = frame_b["signals"]
            context = StepContext(
                tuple(action_from_dict(action) for action in frame["actions"]),
                impacts=signals["impacts"], immersed=signals["immersed"],
                incoming_water=signals["incoming_water"],
            )
            entities, contacts = matter.prepare_contacts(world, context)
            before = [contact_state(entity) for entity in entities]
            matter.settle_contacts(entities, contacts)
            for entity, state in zip(entities, before, strict=True):
                contact = contacts[entity.id]
                values = by_entity[entity.id]
                values.append((offset, contact_features(entity, contact), state, contact_state(entity), contact.steam))
        for values in by_entity.values():
            # 掉出连续片段的实体没有可以滚动对齐的后续状态。
            if any(right[0] != left[0] + 1 for left, right in zip(values, values[1:])):
                raise ValueError("接触样本中的实体轨迹不连续")
            traces.append((values, critical_weight(row), row.get("threshold", row["scenario"])))
    if not traces:
        raise ValueError(f"{split} 未得到有效的阶段 C 接触样本")
    horizon = max(len(values) for values, _, _ in traces)
    shape = len(traces), horizon
    environment = np.zeros((*shape, ENV_DIM), dtype=np.float32)
    prior = np.zeros((*shape, STATE_DIM), dtype=np.float32)
    target = np.zeros_like(prior)
    steam = np.zeros(shape, dtype=np.float32)
    valid = np.zeros(shape, dtype=bool)
    weight = np.empty(len(traces), dtype=np.float32)
    scenarios = []
    for index, (values, emphasis, scenario) in enumerate(traces):
        _, env, before, after, vapor = zip(*values, strict=True)
        steps = len(values)
        environment[index, :steps] = env
        prior[index, :steps] = before
        target[index, :steps] = after
        steam[index, :steps] = vapor
        valid[index, :steps] = True
        weight[index] = emphasis
        scenarios.append(scenario)
    return ContactTraces(environment, prior, target, steam, valid, weight, tuple(scenarios))
