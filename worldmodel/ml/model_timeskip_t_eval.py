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


def scene(seed, case, ticks, mode, model):
    world = WorldState(WorldKey(seed), flat_ground=0.)
    target_region = (1, 0) if case == "cross_wind" else (-2, 2)
    origin = target_region[0] * 128., target_region[1] * 128.
    chunk = world.chunk(target_region)
    chunk.base_temp = -8. if case == "cold_pond" else 17.
    x, z = origin
    if case == "cold_pond":
        chunk.water_depth[10:15, 10:15] = chunk.base_water_depth[10:15, 10:15] = .35
        chunk.ice[10:15, 10:15] = .032
        entity = Entity("subject", "rock", (x + 50., .75, z + 50.), static=True, wetness=.64, temp=65.)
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
    if mode != "present":
        sim.unload(target_region)
    restore_times = []
    first = world.tick
    past_checks = dict(model.statistics) if model is not None else {}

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
        if mode == "split" and offset == ticks // 2:
            restore()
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
    states["crate_pos"] = world.entities["relocated"].pos if "relocated" in world.entities else None
    states["surface_wetness"] = float(world.chunks[target_region].soil_wetness.mean())
    states["surface_ice_max"] = float(world.chunks[target_region].ice.max())
    states["crossing_by_kind"] = {kind: sum(event.kind == kind for event in sim.records.crossings)
                                  for kind in ("entity", "water", "heat")}
    states["water_budget"] = _water_budget(world, sim.records)
    states["restores"] = latency_ms(restore_times)
    states["advance_statistics"] = {key: value - past_checks[key] for key, value in model.statistics.items()
                                    } if model is not None else {}
    return states


def evaluate(model, seconds):
    cases = ("cold_pond", "isolated_burn", "cross_wind")
    train_marker = {"seed": seed_for(SeedPool.TRAINING, 4_370_000), "split": "training",
                    "layout_family": "timeskip-thermal-canopy-training-0"}
    seeds = [seed_for(SeedPool.DEVELOPMENT, 4_400_000 + index) for index in range(len(cases))]
    audit = audit_against_frozen([train_marker, *(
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


def main():
    parser = argparse.ArgumentParser(description="验证 TimeSkip-T 的独立回访开发题")
    parser.add_argument("weight", type=Path)
    parser.add_argument("--seconds", type=int, default=600)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = evaluate(TimeSkipModel.load(args.weight), args.seconds)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
