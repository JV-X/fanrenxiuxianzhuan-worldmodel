"""从每个已核验轨迹提取阶段 C 接触过程的教师目标。"""

from collections import defaultdict
from dataclasses import dataclass, replace

import numpy as np

from worldmodel.exams.generator import sample_world_from_dict
from worldmodel.exams.leakage import audit_against_frozen
from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.ml.datasets import critical_weight
from worldmodel.ml.model_stage_c import ENV_DIM, STATE_DIM, contact_features, contact_state
from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.protocol import StepContext, action_from_dict
from worldmodel.schema.world_state import Ambient, Entity
from worldmodel.sim import stage_c_matter as matter


@dataclass(frozen=True)
class ContactTraces:
    environment: np.ndarray
    prior: np.ndarray
    target: np.ndarray
    steam: np.ndarray
    air_delta: np.ndarray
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
            air = [_air_delta(entity, contacts[entity.id]) for entity in entities]
            matter.settle_contacts(entities, contacts)
            for entity, state, air_delta in zip(entities, before, air, strict=True):
                contact = contacts[entity.id]
                values = by_entity[entity.id]
                values.append((offset, contact_features(entity, contact), state, contact_state(entity), contact.steam, air_delta))
        for entity_id, values in by_entity.items():
            # 掉出连续片段的实体没有可以滚动对齐的后续状态。
            if any(right[0] != left[0] + 1 for left, right in zip(values, values[1:])):
                raise ValueError("接触样本中的实体轨迹不连续")
            weight = critical_weight(row)
            if entity_id == "ignition_target" and row.get("threshold") in ("ignition", "extinction"):
                weight *= 6.
            traces.append((values, weight, row.get("threshold", row["scenario"])))
    if not traces:
        raise ValueError(f"{split} 未得到有效的阶段 C 接触样本")
    return pack_traces(traces)


def pack_traces(traces):
    horizon = max(len(values) for values, _, _ in traces)
    shape = len(traces), horizon
    environment = np.zeros((*shape, ENV_DIM), dtype=np.float32)
    prior = np.zeros((*shape, STATE_DIM), dtype=np.float32)
    target = np.zeros_like(prior)
    steam = np.zeros(shape, dtype=np.float32)
    air_delta = np.zeros(shape, dtype=np.float32)
    valid = np.zeros(shape, dtype=bool)
    weight = np.empty(len(traces), dtype=np.float32)
    scenarios = []
    for index, (values, emphasis, scenario) in enumerate(traces):
        _, env, before, after, vapor, air = zip(*values, strict=True)
        steps = len(values)
        environment[index, :steps] = env
        prior[index, :steps] = before
        target[index, :steps] = after
        steam[index, :steps] = vapor
        air_delta[index, :steps] = air
        valid[index, :steps] = True
        weight[index] = emphasis
        scenarios.append(scenario)
    return ContactTraces(environment, prior, target, steam, air_delta, valid, weight, tuple(scenarios))

def _air_delta(entity, contact):
    dry_copy = replace(entity)
    dry_contact = replace(contact, rain=0., immersion=0., splash=0.)
    matter.settle_contacts((dry_copy,), {dry_copy.id: dry_contact})
    return dry_copy.temp - entity.temp


def supplemental_contacts(*, training_count, development_count, primary=None):
    """仅从独立工况调用老师得到更多热接触标签。"""
    sources = {
        split: [
            {"seed": seed_for(pool, 1_000_000 + index), "split": split,
             "layout_family": f"physical-contact-bench-{split}"}
            for index in range(16)
        ]
        for pool, split in ((SeedPool.TRAINING, "training"), (SeedPool.DEVELOPMENT, "development"))
    }
    provenance = [row for rows in sources.values() for row in rows]
    if primary is not None and any(
        row["seed"] in primary.seed_ids or row["layout_family"] in primary.layout_families for row in provenance
    ):
        raise ValueError("接触补充数据与正式样本用了相同的种子或布局族")
    audit = audit_against_frozen(provenance)
    results = {}
    for split, count in (("training", training_count), ("development", development_count)):
        traces = []
        for index, source in enumerate(sources[split]):
            rng = np.random.default_rng(source["seed"])
            for row_index in range(index, count, len(sources[split])):
                traces.append(_bench_trace(rng, row_index))
        results[split] = pack_traces(traces)
    return results, audit


def _bench_trace(rng, index):
    scenarios = ("dry_contact", "rain_contact", "wading", "splash_contact", "freezing_contact",
                 "metal_contact", "ignition_contact", "extinction_contact", "mild_water_contact")
    scenario = scenarios[index % len(scenarios)]
    material = rng.choice(tuple(MATERIALS))
    if scenario == "metal_contact":
        material = "metal"
    elif scenario in ("ignition_contact", "extinction_contact"):
        material = ("dry_wood", "live_wood", "cloth")[int(rng.integers(3))]
    properties = MATERIALS[material]
    air = float(rng.uniform(-20., 45.))
    temperature = float(rng.uniform(-25., 650.) if rng.random() < .55 else rng.uniform(-25., 55.))
    rain = immersion = splash = 0.
    if scenario in ("rain_contact", "metal_contact"):
        rain = float(rng.uniform())
    if scenario in ("wading", "metal_contact"):
        immersion = 1. if rng.random() < .15 else float(rng.uniform())
    if scenario == "splash_contact" or (scenario == "metal_contact" and rng.random() < .5):
        splash = float(np.exp(rng.uniform(-5., 3.)))
    if scenario == "mild_water_contact":
        temperature = float(rng.uniform(10., 120.))
        splash = float(np.exp(rng.uniform(-2.5, 2.)))
        rain = float(rng.uniform()) if rng.random() < .25 else 0.
    if scenario == "freezing_contact":
        air = float(rng.uniform(-16., 5.))
        rain = float(rng.uniform()) if rng.random() < .5 else 0.
    near_fire = scenario in ("ignition_contact", "extinction_contact")
    wetness = 0. if rng.random() < .45 else float(rng.uniform(0., .8))
    if near_fire:
        threshold = properties.ignition + 90. * wetness
        if scenario == "extinction_contact":
            threshold -= matter.IGNITION_HYSTERESIS
        temperature = threshold + float(rng.uniform(-6., 6.))
    burning = scenario == "extinction_contact" or (
        not near_fire and properties.ignition is not None and temperature > 100. and rng.random() < .6
    )
    entity = Entity("probe", material, (0., 1., 0.), wetness=wetness, temp=temperature, burning=burning,
                    fire_intensity=float(rng.uniform()) if burning else 0.,
                    surface_ice=float(rng.uniform(0., .03)) if rng.random() < .25 else 0.)
    ambient = Ambient(temp=air, humidity=float(rng.uniform()), light=float(rng.uniform()),
                      wind=(float(rng.uniform(0., 25.)), 0., 0.))
    contact = matter.Contact(ambient, properties, rain, immersion, splash, float(rng.uniform(-1., 33.)))
    rows = []
    horizon = 4 if near_fire or index % 7 == 0 else 1
    for tick in range(horizon):
        contact.steam = 0.
        features, prior = contact_features(entity, contact), contact_state(entity)
        air_delta = _air_delta(entity, contact)
        matter.settle_contacts((entity,), {entity.id: contact})
        rows.append((tick, features, prior, contact_state(entity), contact.steam, air_delta))
    return rows, 3. if near_fire else 1., scenario
