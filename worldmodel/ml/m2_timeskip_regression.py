"""使用已交付的模型和原始输入复测 M1 的两项回访遗留。"""

import argparse
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
from time import perf_counter, process_time

from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.ml.backends import register_checkpoints
from worldmodel.ml.model_timeskip_t import TimeSkipModel
from worldmodel.ml.model_timeskip_t_eval import scene
from worldmodel.runtime.s3_layout import decorate
from worldmodel.runtime.s3_playtest import CHECKPOINTS, NATIVE, SURFACE_NATIVE
from worldmodel.runtime.service import SimulationService
from worldmodel.schema.units import TICK_RATE
from worldmodel.sim.timeskip_ref import _crossings_by_tick


class ColdPondTrace(TimeSkipModel):
    def advance_gap(self, world, records, requested_end):
        start = world.tick
        advanced = super().advance_gap(world, records, requested_end)
        if advanced:
            chunk = world.chunks[-2, 2]
            pond = slice(10, 15), slice(10, 15)
            self.segments.append({
                "from_tick": start,
                "to_tick": world.tick,
                "ice_max_m": float(chunk.ice[pond].max()),
                "water_temp_min_c": float(chunk.water_temp[pond].min()),
                "air_temp_min_c": float(chunk.temp[1, 5:8, 5:8].min()),
            })
        return advanced


def cold_pond(weight):
    model = ColdPondTrace.load(weight)
    seed = seed_for(SeedPool.DEVELOPMENT, 4_400_000)
    ticks = TICK_RATE * 600
    routes = {"present": scene(seed, "cold_pond", ticks, "present", None)}
    for route in ("away", "split"):
        model.segments = []
        routes[route] = scene(seed, "cold_pond", ticks, route, model)
        routes[route]["learned_segments"] = model.segments
        routes[route]["ice_error_m"] = routes[route]["surface_ice_max"] - routes["present"]["surface_ice_max"]
    return {"seed": seed, "elapsed_ticks": ticks, "weight": str(weight.resolve()), "routes": routes}


def _step_requests(log, first_tick, last_tick):
    expected = first_tick
    with log.open(encoding="utf-8") as source:
        for line in source:
            entry = json.loads(line)
            if entry.get("type") != "input" or not first_tick <= entry["tick"] <= last_tick:
                continue
            request = entry["data"]
            if entry["tick"] != expected or request.get("op") != "step" or request.get("ticks", 1) != 1:
                raise ValueError(f"第 {expected} 步的记录缺失、重复或不是单步输入")
            yield expected, request
            expected += 1
    if expected <= last_tick:
        raise ValueError(f"从第 {expected} 步开始缺少实机输入")


def burn_return(weights, save, inputs, last_tick, save_before=None):
    os.environ["WORLDMODEL_STAGE_A_NATIVE"] = str(weights / NATIVE)
    if (weights / SURFACE_NATIVE).is_file():
        os.environ["WORLDMODEL_SURFACE_NATIVE"] = str(weights / SURFACE_NATIVE)
    specifications = [f"{stage}:{name}={weights / filename}"
                      for stage, (name, filename) in CHECKPOINTS.items()]
    service = SimulationService(
        backends=register_checkpoints(specifications, device="cpu", environment_device="cpu"),
        default_backends={stage: name for stage, (name, _) in CHECKPOINTS.items()},
        decorate_generators=decorate,
    )
    restores = []
    try:
        snapshot = service.handle({"op": "load", "path": str(save)})
        initial_tick = snapshot["tick"]
        if last_tick <= initial_tick:
            raise ValueError("结束步必须晚于存档中的步")
        simulator = service._simulator
        model = simulator.time_skip

        def trace_restore(world, records, coord, run_tick):
            saved = records.offscreen[coord]
            replayed = {coord, *saved.neighbors}
            crossing_ticks = _crossings_by_tick(records, coord, replayed, saved.tick, world.tick)
            before = dict(model.statistics)
            start, cpu_start = perf_counter(), process_time()
            result = model(world, records, coord, run_tick)
            restores.append({
                "tick": world.tick,
                "region": coord,
                "unloaded_tick": saved.tick,
                "elapsed_seconds": perf_counter() - start,
                "cpu_seconds": process_time() - cpu_start,
                "advance_statistics": {key: value - before[key] for key, value in model.statistics.items()},
                "crossing_ticks": len(crossing_ticks),
                "crossings": dict(Counter(event.kind for events in crossing_ticks.values() for event, _ in events)),
            })
            return result

        simulator.time_skip = trace_restore
        steps_with_restores = {}
        cpu_with_restores = {}
        for tick, request in _step_requests(inputs, initial_tick + 1, last_tick):
            if tick == last_tick and save_before is not None:
                service.handle({"op": "save", "path": str(save_before)})
            previous_count = len(restores)
            start, cpu_start = perf_counter(), process_time()
            snapshot = service.handle(request)
            elapsed = perf_counter() - start
            cpu_elapsed = process_time() - cpu_start
            if snapshot["tick"] != tick:
                raise ValueError(f"收到的步号 {snapshot['tick']} 与第 {tick} 步输入不符")
            if tick == last_tick or len(restores) != previous_count:
                steps_with_restores[tick] = elapsed
                cpu_with_restores[tick] = cpu_elapsed

        records = simulator.records.to_dict()
        history_fields = ("actions", "crossings", "pending_arrivals", "delivered_arrivals", "offscreen")
        return {
            "save": str(save.resolve()),
            "inputs": str(inputs.resolve()),
            "weights": str(weights.resolve()),
            "initial_tick": initial_tick,
            "end_tick": last_tick,
            "steps_with_restores_seconds": steps_with_restores,
            "steps_with_restores_cpu_seconds": cpu_with_restores,
            "restores": restores,
            "entity_ids": sorted(simulator.world.entities),
            "fragment_poses": {entity.id: (entity.pos, entity.vel, entity.solid, entity.attached_to)
                               for entity in simulator.world.entities.values()
                               if entity.kind in {"pine_fragment", "trial_rock_fragment", "ember"}},
            "events": records["events"],
            "history_counts": {key: len(records[key]) for key in history_fields},
            "history_digests": {
                key: sha256(json.dumps(records[key], sort_keys=True).encode("utf-8")).hexdigest()
                for key in history_fields
            },
        }
    finally:
        service.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cases = parser.add_subparsers(dest="case", required=True)
    pond = cases.add_parser("cold-pond", help="600 秒冷潭原地、一次离开和分次回访")
    pond.add_argument("weight", type=Path)
    pond.add_argument("--output", type=Path, required=True)
    burn = cases.add_parser("burn-return", help="从 S3 原始实机存档和事件记录复跑燃烧区回访")
    burn.add_argument("weights", type=Path, help="S3 实机包内 weights 目录，含两份原生动态库")
    burn.add_argument("save", type=Path)
    burn.add_argument("inputs", type=Path)
    burn.add_argument("--stop-tick", type=int, default=2392)
    burn.add_argument("--save-before", type=Path)
    burn.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    if args.case == "cold-pond":
        report = cold_pond(args.weight)
    else:
        report = burn_return(args.weights, args.save, args.inputs, args.stop_tick, args.save_before)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(args.output)


if __name__ == "__main__":
    main()
