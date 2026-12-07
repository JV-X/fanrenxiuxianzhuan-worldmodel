"""采集独立导电样本、拟合四类路径专家并对比雷击世界步。"""

import argparse
from collections import defaultdict
import json
from pathlib import Path
from time import perf_counter_ns

import numpy as np
from safetensors.numpy import save_file

from worldmodel.exams.leakage import audit_against_frozen
from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.ml.electric_matter import MODEL_FORMAT, ElectricMatterModel
from worldmodel.ml.eval_suite import latency_ms
from worldmodel.schema.protocol import Action, StepContext
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim.engine import DEFAULT_STAGES, Simulator
from worldmodel.sim.stage_c_electric import (
    ElectricEdge, _attenuate_reference, _conduct, _effects_reference, _struck_object, _top, apply_lightning,
)
from worldmodel.sim.stage_c_matter import prepare_contacts, settle_contacts, step as matter_step

_SEED_BASE = 372_000
_KINDS = ("pond", "metal_chain", "isolated_pool", "cross_chunk", "weak_edge", "ordinary_rain")


def _provenance(pool, index, family):
    label = "training" if pool == SeedPool.TRAINING else "development"
    return {
        "seed": seed_for(pool, _SEED_BASE + index),
        "split": label,
        "layout_family": f"electric-matter-{label}-{family}",
    }


def _fit_cutoff(seed):
    # 黑盒查找老师能在显式目标上记录电荷的最小输入。阈值随权重导出。
    world = WorldState(WorldKey(seed), flat_ground=0.)
    origin = (6., .5, 10.)
    actor = Entity("probe", "flesh", origin, static=True)
    world.add(actor)
    entities, contacts = prepare_contacts(world, StepContext())
    rejected, accepted = 0., 1.
    for _ in range(60):
        attempt = (rejected + accepted) / 2.
        response = _conduct(world, entities, origin, actor, attempt, contacts)
        if actor.id in response:
            accepted = attempt
        else:
            rejected = attempt
    return rejected


def fit(path, *, training_count, seed=17):
    path = Path(path)
    if training_count < 16 or path.exists():
        raise ValueError("导电训练至少 16 条，并需要新权重路径")
    sources = [_provenance(SeedPool.TRAINING, index, "edge-experiments") for index in range(training_count)]
    # 对拟合与评测使用的布局族和种子一起预检。开发数值由评测入口独立生成。
    held_out = [_provenance(SeedPool.DEVELOPMENT, index, _KINDS[index % len(_KINDS)]) for index in range(120)]
    rollout = [_provenance(SeedPool.DEVELOPMENT, 200 + index, f"{kind}-rollout")
               for index, kind in enumerate(_KINDS)]
    audit = audit_against_frozen([*sources, *held_out, *rollout])
    audit["training_samples"] = len(sources)
    audit["development_scenarios"] = len(held_out) + len(rollout)
    edge_inputs, edge_targets = defaultdict(list), defaultdict(list)
    effect_inputs, effect_targets = defaultdict(list), defaultdict(list)
    for index, source in enumerate(sources):
        rng = np.random.default_rng([source["seed"], seed])
        edge = ElectricEdge(index % len(ElectricEdge))
        conductivity = rng.uniform()
        charge = rng.uniform()
        direct = bool(index % 2)
        edge_inputs[edge].append((charge, charge * conductivity))
        edge_targets[edge].append(_attenuate_reference(edge, conductivity, charge))
        effect_inputs[direct].append((charge,))
        effect_targets[direct].append(_effects_reference(charge, direct))
    edge_weights = np.stack([
        np.linalg.lstsq(edge_inputs[edge], edge_targets[edge], rcond=None)[0] for edge in ElectricEdge
    ]).astype(np.float16)
    effect_weights = np.stack([
        np.linalg.lstsq(effect_inputs[direct], effect_targets[direct], rcond=None)[0][0] for direct in (False, True)
    ]).astype(np.float16)
    cutoff = _fit_cutoff(sources[0]["seed"])
    path.parent.mkdir(parents=True, exist_ok=True)
    save_file(
        {"edge_weights": edge_weights, "effect_weights": effect_weights, "event_floor": np.array([cutoff])},
        path, metadata={"format": MODEL_FORMAT},
    )
    return ElectricMatterModel.load(path), audit


def _scene(seed, kind, *, strength=None):
    rng = np.random.default_rng(seed)
    world = WorldState(WorldKey(seed), flat_ground=0.)
    rotation = int(rng.integers(4))
    origins = ((126., 18.), (18., 126.), (130., 18.), (18., 130.))
    origin = origins[rotation] if kind == "cross_chunk" else (22., 26.)
    extent = 4 if kind in ("cross_chunk", "weak_edge") else int(rng.integers(3, 6))
    conductivity = kind != "metal_chain"

    def spot(offset, lateral=0.):
        dx, dz = ((offset, lateral), (-lateral, offset), (-offset, -lateral), (lateral, -offset))[rotation]
        return origin[0] + dx, origin[1] + dz

    def add(name, offset, lateral, material="flesh"):
        x, z = spot(offset, lateral)
        actor = Entity(name, material, (x, .55, z), static=True, kind="character" if material == "flesh" else "object")
        world.add(actor)
        return actor

    def wet(offset):
        chunk, row, col = world.surface_cell(*spot(offset))
        chunk.water_depth[row, col] = chunk.base_water_depth[row, col] = float(rng.uniform(.4, .9))

    if conductivity:
        for index in range(extent):
            wet(index * 4.)
        if kind != "cross_chunk":
            wet((extent + 1) * 4.)
        add("near", 0. if kind == "weak_edge" else 4., 0.)
        add("far", (extent - 1) * 4., 0.)
        if kind == "isolated_pool":
            add("island", (extent + 1) * 4., 0.)
        add("shore", 4., 4.)
        x, z = spot(0.)
        action = Action("lightning", position=(x, .3, z),
                        amount=float(rng.uniform(.25, 1.) if strength is None else strength))
        if kind == "ordinary_rain":
            action = Action("weather", vector=(.55, 0., 0.))
    else:
        metal = add("rod", 0., 0., "metal")
        for index in range(1, extent):
            add(f"link-{index}", index, 0., "metal")
        add("near", extent, 0.)
        add("shore", extent, 1.25)
        action = Action("lightning", position=metal.pos, target=metal.id, amount=float(rng.uniform(.3, 1.)))
    return world, action


def _strike_snapshot(seed, kind, strike, *, strength=None, route=None):
    world, action = _scene(seed, kind, strength=strength)
    context = StepContext((action,))
    entities, contacts = prepare_contacts(world, context)
    settle_contacts(entities, contacts)
    route_latency = None
    if route is not None and action.kind == "lightning":
        struck = _struck_object(world, entities, action.position, action.target, False)
        position = _top(struck) if struck is not None else action.position
        before_route = perf_counter_ns()
        route(world, entities, position, struck, action.amount or 1., contacts)
        route_latency = perf_counter_ns() - before_route
    heat = defaultdict(list)
    before = perf_counter_ns()
    strike(world, entities, contacts, heat, context)
    elapsed = perf_counter_ns() - before
    by_entity = {
        entity.id: (sum(heat[entity.id]), 100. - entity.health)
        for entity in entities
    }
    events = tuple((event.kind, event.target) for event in context.drafts
                   if event.kind in ("lightning", "electric_shock"))
    return by_entity, events, elapsed, route_latency


def _world_step(seed, kind, strike):
    world, action = _scene(seed, kind)
    def with_current(state, context):
        matter_step(state, context, electric=strike)

    simulator = Simulator(world, stages=(*DEFAULT_STAGES[:2], with_current, DEFAULT_STAGES[3]))
    events = simulator.step((action,))
    events = [*events, *(event for _ in range(7) for event in simulator.step())]
    return {
        "shocks": [(event.tick, event.target) for event in events if event.kind == "electric_shock"],
        "lightning": sum(event.kind == "lightning" for event in events),
        "health": {identifier: entity.health for identifier, entity in world.entities.items()},
        "temperature": {identifier: entity.temp for identifier, entity in world.entities.items()},
    }


def evaluate(model, count=120, *, world_steps=True):
    sources = [_provenance(SeedPool.DEVELOPMENT, i, _KINDS[i % len(_KINDS)]) for i in range(count)]
    zero = ElectricMatterModel(np.zeros_like(model.edge_weights), np.zeros_like(model.effect_weights), model.event_floor)
    totals = {}
    elapsed = []
    route_elapsed = []
    for index, source in enumerate(sources):
        kind = _KINDS[index % len(_KINDS)]
        score = totals.setdefault(kind, {"cases": 0, "entities": 0, "heat_error": 0., "damage_error": 0.,
                                        "zero_heat_error": 0., "zero_damage_error": 0.,
                                        "matching_events": 0, "zero_matching_events": 0})
        seed = source["seed"]
        strength = None
        if kind == "weak_edge":
            # 试验强度来自粗细不同的独立随机取值，包含微弱输入双侧。
            strength = float(np.random.default_rng(seed).uniform(.015, .09))
        reference, events, _, _ = _strike_snapshot(seed, kind, apply_lightning, strength=strength)
        current, candidate_events, latency, route_latency = _strike_snapshot(
            seed, kind, model.apply_lightning, strength=strength, route=model._conduct,
        )
        ablated, ablated_events, _, _ = _strike_snapshot(seed, kind, zero.apply_lightning, strength=strength)
        elapsed.append(latency)
        if route_latency is not None:
            route_elapsed.append(route_latency)
        score["cases"] += 1
        score["matching_events"] += sorted(candidate_events) == sorted(events)
        score["zero_matching_events"] += sorted(ablated_events) == sorted(events)
        for identifier, expected in reference.items():
            predicted = current[identifier]
            baseline = ablated[identifier]
            score["entities"] += 1
            score["heat_error"] += abs(predicted[0] - expected[0])
            score["damage_error"] += abs(predicted[1] - expected[1])
            score["zero_heat_error"] += abs(baseline[0] - expected[0])
            score["zero_damage_error"] += abs(baseline[1] - expected[1])
    for score in totals.values():
        for key in ("heat_error", "damage_error", "zero_heat_error", "zero_damage_error"):
            score[key] /= score["entities"]
    comparisons = {}
    if world_steps:
        for index, kind in enumerate(_KINDS):
            seed = _provenance(SeedPool.DEVELOPMENT, 200 + index, f"{kind}-rollout")["seed"]
            comparisons[kind] = {
                "reference": _world_step(seed, kind, apply_lightning),
                "candidate": _world_step(seed, kind, model.apply_lightning),
                "zero": _world_step(seed, kind, zero.apply_lightning),
            }
    return {
        "by_case": totals, "route_latency": latency_ms(route_elapsed),
        "strike_with_visuals_latency": latency_ms(elapsed), "world_steps": comparisons,
    }


def main():
    parser = argparse.ArgumentParser(description="训练并评测阶段 C 导电模型")
    parser.add_argument("output", type=Path)
    parser.add_argument("--training-count", type=int, default=4800)
    parser.add_argument("--seed", type=int, default=17)
    args = parser.parse_args()
    model, audit = fit(args.output / "electric.safetensors", training_count=args.training_count, seed=args.seed)
    report = {"audit": audit, "parameter_count": model.parameter_count, "development": evaluate(model)}
    content = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    (args.output / "electric-report.json").write_text(content, encoding="utf-8")
    print(content, end="")


if __name__ == "__main__":
    main()
