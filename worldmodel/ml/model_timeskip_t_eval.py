"""用独立开发世界对照原地、离开和分两次返回。"""

import argparse
import json
from pathlib import Path
from time import perf_counter_ns

import numpy as np

from worldmodel.exams.leakage import audit_against_frozen
from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.ml.eval_suite import latency_ms
from worldmodel.ml.model_timeskip_t import TimeSkipModel
from worldmodel.schema.protocol import Action
from worldmodel.schema.units import SURFACE_CELL_M, TICK_RATE
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim.engine import Simulator


class ZeroOutput:
    parameters = 0

    def predict(self, raw):
        return np.zeros_like(raw.state)


def _water_budget(world, records):
    area = SURFACE_CELL_M**2
    flows = tuple(event for event in records.crossings if event.kind == "water")
    pending = sum(event.strength for event in flows if event.key in records.pending_arrivals) * area
    moved = sum(event.strength for event in flows) * area
    current = sum(float(np.maximum(chunk.water_depth - chunk.base_water_depth, 0.).sum())
                  for chunk in world.chunks.values()) * area
    directional = {}
    for event in flows:
        direction = f"{event.from_region}->{event.to_region}"
        summary = directional.setdefault(direction, {"records": 0, "volume_m3": 0.})
        summary["records"] += 1
        summary["volume_m3"] += event.strength * area
    return {
        "active_water_above_baseline_m3": current,
        "pending_water_m3": pending,
        "all_crossings_gross_m3": moved,
        "by_direction": directional,
    }


def scene(seed, case, ticks, mode, model, *, include_ice_grid=False):
    world = WorldState(WorldKey(seed), flat_ground=0.)
    target_region = {"cross_wind": (1, 0), "cooling_pond": (3, -2)}.get(case, (-2, 2))
    origin = target_region[0] * 128., target_region[1] * 128.
    chunk = world.chunk(target_region)
    chunk.base_temp = {"cold_pond": -8., "cooling_pond": 4.}.get(case, 17.)
    x, z = origin
    if case == "cold_pond":
        chunk.water_depth[10:15, 10:15] = chunk.base_water_depth[10:15, 10:15] = .35
        chunk.ice[10:15, 10:15] = .032
        entity = Entity("subject", "rock", (x + 50., .75, z + 50.), static=True, wetness=.64, temp=65.)
    elif case == "cooling_pond":
        world.tick = world.day_ticks // 2
        chunk.water_depth[6:12, 9:15] = chunk.base_water_depth[6:12, 9:15] = .29
        chunk.water_temp[6:12, 9:15] = 11.
        entity = Entity("subject", "rock", (x + 47., .73, z + 36.), static=True, wetness=.5, temp=10.)
    elif case == "isolated_burn":
        entity = Entity("subject", "live_wood", (x + 80., .5, z + 76.), static=True, temp=465.,
                        fire_intensity=.78, burning=True, fuel=.18, char_level=.82)
    else:
        world.chunk((0, 0))
        source = Entity("candle", "dry_wood", (x - 2., .5, z + 69.), static=True, temp=210.)
        world.add(source)
        world.add(Entity("relocated", "rock", (x + 40., .5, z + 91.), mass=30.))
        entity = Entity("subject", "dry_wood", (x + 2.5, .5, z + 69.), static=True, temp=220.)
    world.add(entity)
    sim = Simulator(world, time_skip=model)
    target_ids = sorted(world.entities)
    sim.step((Action("push", target="relocated", vector=(.5, 0., 0.)),) if case == "cross_wind" else ())
    initial_air = float(world.ambient(entity.pos).temp)
    if mode != "present":
        sim.unload(target_region)
    restore_times = []
    first = world.tick
    past_checks = dict(model.statistics) if model is not None else {}
    midpoint_ice = None

    def restore():
        start = perf_counter_ns()
        sim.restore(target_region)
        restore_times.append(perf_counter_ns() - start)

    for offset in range(1, ticks + 1):
        if case != "cross_wind":
            actions = ()
        elif offset == ticks // 5:
            actions = (Action("wind", vector=(13., 0., 0.), duration=TICK_RATE * 6),)
        elif offset == ticks // 5 + 60:
            actions = (Action("fire", position=(x - 4., .5, z + 69.), vector=(3., 0., 0.), amount=520.),)
        elif offset == ticks // 5 + 60 + TICK_RATE * 12:
            actions = (Action("water", position=entity.pos, target=entity.id, amount=1.8),)
        else:
            actions = ()
        sim.step(actions)
        if offset == ticks // 2:
            if mode == "split":
                restore()
            if include_ice_grid and mode != "away":
                midpoint_ice = world.chunks[target_region].ice.tolist()
            if mode == "split":
                sim.unload(target_region)
    if mode != "present":
        restore()
    subject = world.entities["subject"]
    states = {key: getattr(subject, key) for key in ("temp", "wetness", "fire_intensity", "char_level",
                                                    "burning", "integrity", "solid", "fuel", "surface_ice")}
    edges = [(event.tick - first, event.kind) for event in sim.records.events.values()
             if event.target == subject.id and event.kind in ("ignition", "extinguish", "burnout")]
    states["edges"] = sorted(edges)
    states["identity"] = sorted(world.entities) == target_ids
    states["air_temp_c"] = [initial_air, float(world.ambient(subject.pos).temp)]
    states["crate_pos"] = world.entities["relocated"].pos if "relocated" in world.entities else None
    states["surface_wetness"] = float(world.chunks[target_region].soil_wetness.mean())
    states["surface_ice_max"] = float(world.chunks[target_region].ice.max())
    if include_ice_grid:
        states["surface_ice_grid"] = world.chunks[target_region].ice.tolist()
        states["midpoint_ice_grid"] = midpoint_ice
    states["crossing_by_kind"] = {kind: sum(event.kind == kind for event in sim.records.crossings)
                                  for kind in ("entity", "water", "heat")}
    states["water_budget"] = _water_budget(world, sim.records)
    states["restores"] = latency_ms(restore_times)
    states["advance_statistics"] = {key: value - past_checks[key] for key, value in model.statistics.items()
                                    } if model is not None else {}
    return states


def evaluate(model, seconds, *, include_cooling_pond=False):
    cases = ("cold_pond", "isolated_burn", "cross_wind")
    training_markers = [{"seed": seed_for(SeedPool.TRAINING, 4_370_000), "split": "training",
                         "layout_family": "timeskip-thermal-canopy-training-0"}]
    if model.immersion is not None:
        training_markers.append({"seed": seed_for(SeedPool.TRAINING, 4_385_000), "split": "training",
                                 "layout_family": "timeskip-water-contact-training-0"})
    seeds = [seed_for(SeedPool.DEVELOPMENT, 4_400_000 + index) for index in range(len(cases))]
    if include_cooling_pond:
        cases = (*cases, "cooling_pond")
        seeds.append(seed_for(SeedPool.DEVELOPMENT, 4_413_300))
    audit = audit_against_frozen([*training_markers, *(
        {"seed": seed, "split": "development", "layout_family": f"timeskip-route-{case}"}
        for seed, case in zip(seeds, cases, strict=True)
    )])
    zeros = TimeSkipModel(ZeroOutput(), ZeroOutput())
    result = {}
    for seed, case in zip(seeds, cases, strict=True):
        ticks = int(seconds * TICK_RATE)
        routes = {"present": scene(seed, case, ticks, "present", None)}
        for name, backend, mode in (("away", model, "away"), ("split", model, "split"),
                                    ("zero_away", zeros, "away")):
            routes[name] = scene(seed, case, ticks, mode, backend)
        baseline = routes["present"]
        result[case] = {"routes": routes, "both_restore_identity": all(routes[name]["identity"] for name in ("away", "split")),
                        "both_restore_qualitative": all(
                            (routes[name]["burning"], routes[name]["integrity"] == 0., routes[name]["solid"]) ==
                            (baseline["burning"], baseline["integrity"] == 0., baseline["solid"])
                            for name in ("away", "split")),
                        "both_restore_event_ticks_exact": all(routes[name]["edges"] == baseline["edges"]
                                                              for name in ("away", "split"))}
        print(json.dumps({"case": case, "routes": routes}, ensure_ascii=False), flush=True)
    return {"audit": audit, "seconds_per_route": seconds, "cases": result}


def late_heat_scene(seed, scenario, mode, model, *, stages=None):
    """在不同布局的独立开发区把相同的延迟越界热量送达三条路线。"""
    from worldmodel.schema.ledger import Crossing
    from worldmodel.sim.engine import DEFAULT_STAGES

    world = WorldState(WorldKey(seed), flat_ground=0.)
    region = (-3, 5) if scenario == 1 else (4 + scenario, -6)
    origin = (region[0] - 1, region[1])
    x, z = region[0] * 128., region[1] * 128.
    chunk = world.chunk(region)
    chunk.base_temp = (8., 23., 29.)[scenario]
    chunk.base_humidity = (.25, .65, .42)[scenario]
    material = ("cloth", "live_wood", "dry_wood")[scenario]
    subject = Entity("receiver", material, (x + 7., .65, z + 36. + 8. * scenario), static=True,
                     temp=(65., 30., -4.)[scenario], wetness=(.25, 0., .12)[scenario])
    world.add(subject)
    initial_entity_ids = sorted(world.entities)
    first_heat = TICK_RATE * (158 + 35 * scenario)
    heat_duration = 250
    horizon = first_heat + heat_duration
    dose = (3.4, 4.8, 3.2)[scenario]
    track = []

    if stages is None:
        stages = DEFAULT_STAGES
    ambient, physics, matter, ledger = stages
    def physics_with_active_flow(state, ctx):
        physics(state, ctx)
        if not ctx.replaying and mode == "present" and first_heat <= state.tick < first_heat + heat_duration:
            ctx.heat[subject.id] = dose

    def traced_matter(state, ctx):
        recipient = state.entities.get(subject.id)
        if recipient is not None and first_heat - 3 <= state.tick < first_heat + heat_duration:
            point = (state.tick, recipient.temp, recipient.wetness, recipient.burning,
                     ctx.heat.get(subject.id, 0.), state.ambient(recipient.pos).temp)
            track.append(point)
        matter(state, ctx)

    sim = Simulator(world, stages=(ambient, physics_with_active_flow, traced_matter, ledger), time_skip=model)
    sim.step()
    if mode != "present":
        sim.unload(region)
    before = dict(model.statistics) if model is not None else {}
    for tick in range(2, horizon + 1):
        if first_heat <= tick < first_heat + heat_duration:
            sim.records.record_crossing(Crossing(tick, "heat", origin, region, subject.pos, dose,
                                                 "distant-source", subject.id))
        sim.step()
        if mode == "split" and tick == first_heat * 2 // 3:
            sim.restore(region)
            sim.unload(region)
    if mode != "present":
        sim.restore(region)
    events = sorted((event.tick, event.kind) for event in sim.records.events.values()
                    if event.target == subject.id and event.kind in ("ignition", "extinguish", "burnout"))
    return {"events": events, "initial_entity_ids": initial_entity_ids, "entity_ids": sorted(world.entities),
            "first_heat": first_heat, "trace": track[:12],
            "ticks": horizon, "statistics": {key: value - before[key] for key, value in model.statistics.items()}
            if model is not None else {}}


def evaluate_late_heat(model, stages):
    marker = {"seed": seed_for(SeedPool.TRAINING, 4_370_000), "split": "training",
              "layout_family": "timeskip-thermal-canopy-training-0"}
    seeds = [seed_for(SeedPool.DEVELOPMENT, 4_412_200 + index) for index in range(3)]
    audit = audit_against_frozen([marker, *(
        {"seed": seed, "split": "development", "layout_family": f"timeskip-development-late-heat-{index}"}
        for index, seed in enumerate(seeds)
    )])
    cases, checks = {}, {}
    for index, seed in enumerate(seeds):
        cases[index] = {}
        for mode in ("present", "away", "split"):
            result = late_heat_scene(seed, index, mode, model, stages=stages)
            cases[index][mode] = result
            print(json.dumps({"case": index, "route": mode, **result}, ensure_ascii=False), flush=True)
        present, away, split = (cases[index][mode] for mode in ("present", "away", "split"))
        expected_ids = present["initial_entity_ids"]
        checks[index] = {
            "active_route_ignites": any(kind == "ignition" for _, kind in present["events"]),
            "event_ticks_equal": present["events"] == away["events"] == split["events"],
            "entity_counts_equal": all(len(route["entity_ids"]) == len(expected_ids)
                                       for route in (present, away, split)),
            "entity_ids_equal": all(route["entity_ids"] == expected_ids for route in (present, away, split)),
        }
    passed = all(all(case.values()) for case in checks.values())
    return {"audit": audit, "heat_tail_ticks": model.heat_tail, "cases": cases, "checks": checks, "passed": passed}


def main() -> int:
    parser = argparse.ArgumentParser(description="验证 TimeSkip-T 的独立回访开发题")
    parser.add_argument("weight", type=Path)
    parser.add_argument("--seconds", type=int, default=600)
    scenarios = parser.add_mutually_exclusive_group()
    scenarios.add_argument("--late-heat", action="store_true")
    scenarios.add_argument("--cooling-pond", action="store_true", help="补充从午后开始降温的池塘场景")
    parser.add_argument("--stage-a", type=Path)
    parser.add_argument("--stage-b", type=Path)
    parser.add_argument("--stage-c", type=Path)
    parser.add_argument("--environment-device", choices=("cpu", "gpu"))
    parser.add_argument("--heat-tail-seconds", type=int)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    model = TimeSkipModel.load(args.weight)
    if args.heat_tail_seconds is not None:
        if args.heat_tail_seconds < 0:
            parser.error("入热前稳定时长不可小于零")
        model.heat_tail = args.heat_tail_seconds * TICK_RATE
    if args.late_heat:
        from worldmodel.ml.backends import register_checkpoints
        from worldmodel.runtime.service import REFERENCE_BACKENDS

        specifications = [f"{stage}:development={filename}" for stage, filename in (
            ("A", args.stage_a), ("B", args.stage_b), ("C", args.stage_c),
        ) if filename is not None]
        registered = register_checkpoints(specifications, environment_device=args.environment_device)
        stages = tuple(registered[stage]["development"] if stage in registered else REFERENCE_BACKENDS[stage]
                       for stage in "ABCD")
        result = evaluate_late_heat(model, stages)
    else:
        result = evaluate(model, args.seconds, include_cooling_pond=args.cooling_pond)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return int(args.late_heat and not result["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
