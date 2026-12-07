"""通过正式服务进程检查自然地形的循环，并统计端到端单步延迟。"""

import argparse
import json
from math import ceil, dist
from pathlib import Path
import platform
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.schema.units import TICK_RATE


SAMPLES = 240
SEED = seed_for(SeedPool.DEVELOPMENT, 424)


def _request(process, op, *, timings=None, **fields):
    process.stdin.write(json.dumps({"op": op, **fields}) + "\n")
    process.stdin.flush()
    line = process.stdout.readline()
    if not line:
        raise RuntimeError(f"服务进程在 {op} 时退出，请求 ID 为 {fields.get('id')}")
    reply = json.loads(line)
    if not reply["ok"] or reply["op"] != op:
        raise RuntimeError(f"{op} 失败：{reply}")
    if timings is not None:
        samples = reply.get("step_ns")
        if not isinstance(samples, list) or len(samples) != fields.get("ticks", 1) or any(
            type(value) is not int or value <= 0 for value in samples
        ):
            raise RuntimeError("服务步进计时缺失或与请求步数不符")
        timings.extend(value / 1e6 for value in samples)
    return reply["snapshot"]


def _actions(tick):
    if tick <= 24:
        movement = {"kind": "move", "vector": [1., 0., 0.]}
    elif tick <= 48:
        movement = {"kind": "run", "vector": [1., 0., 0.]}
    elif tick == 49:
        movement = {"kind": "jump"}
    elif tick < 64:
        return []
    elif tick <= 87:
        movement = {"kind": "fly", "vector": [1., 1., 0.]}
    else:
        movement = {"kind": "waypoint", "vector": [1., 0., 0.], "amount": 55.}
    actions = [{"target": "player", **movement}]
    if tick == 117:
        actions.append({"kind": "weather", "vector": [.6, 0., 0.]})
    if tick == 151:
        actions.append({"kind": "wind", "vector": [0., 0., 20.], "duration": 60})
    if tick == 205:
        actions.append({"kind": "weather", "vector": [0., 0., 0.]})
    return actions


def _percentile(sorted_samples, percentile):
    return sorted_samples[ceil(percentile * len(sorted_samples)) - 1]


def _internal_timings(samples):
    ordered = sorted(samples)
    p99 = _percentile(ordered, .99)
    return {
        "p50_ms": round(_percentile(ordered, .50), 6),
        "p99_ms": round(p99, 6),
        "p99_under_3_ms": p99 < 3.,
    }


def _start_configured(process, modules, **fields):
    if "G" in modules:
        fields["generator_backend"] = modules["G"]
    snapshot = _request(process, "start", **fields)
    for stage, backend in sorted(modules.items()):
        if stage != "G":
            snapshot = _request(process, "switch_module", stage=stage, backend=backend)
    if any(snapshot["modules"].get(stage) != backend for stage, backend in modules.items()):
        raise RuntimeError("运行服务未切入指定候选")
    return snapshot


def _exercise(process, save_path, *, modules, measure_internal=False):
    start = _start_configured(process, modules, seed=SEED)
    if start["tick"] != 0 or start["tick_rate"] != TICK_RATE or len(start["active_chunks"]) != 25:
        raise RuntimeError("开局未就绪或未进入默认精算窗口")
    elapsed = []
    internal = [] if measure_internal else None
    crossings = []
    entities = []
    observed_rain = 0.
    collision_misses = 0
    current_chunk = start["current_chunk"]
    for tick in range(1, SAMPLES + 1):
        begin = perf_counter()
        state = _request(process, "step", timings=internal, id=tick, actions=_actions(tick))
        step_ms = (perf_counter() - begin) * 1000
        elapsed.append(step_ms)
        if state["tick"] != tick or len(state["active_chunks"]) != 25:
            raise RuntimeError(f"第 {tick} 步的时钟或精算窗口与预期不符")
        if current_chunk != state["current_chunk"]:
            crossings.append(step_ms)
            current_chunk = state["current_chunk"]
        collision_misses += not state["collision_prefetched"]
        observed_rain = max(observed_rain, state["ambient"]["rain"])
        entities.append(len(state["entities"]))

    if not crossings or not observed_rain:
        raise RuntimeError("本轮样例没有同时触发跨区及有雨变化")
    _request(process, "save", path=str(save_path))
    expected = _request(process, "step")
    loaded = _request(process, "load", path=str(save_path))
    if loaded["tick"] != SAMPLES or loaded["player"] != state["player"]:
        raise RuntimeError("读档没有恢复第 240 步的玩家状态")
    if _request(process, "step") != expected:
        raise RuntimeError("续推结果与读档前的对照结果不一致")

    elapsed.sort()
    budget_ms = 1000 / TICK_RATE
    p99_ms = _percentile(elapsed, .99)
    return {
        "platform": platform.platform(),
        "seed": SEED,
        "samples": len(elapsed),
        "active_chunks": len(start["active_chunks"]),
        "min_entities": min(entities),
        "max_entities": max(entities),
        "boundary_crossings": len(crossings),
        "max_boundary_ms": round(max(crossings), 3),
        "collision_prefetch_misses": collision_misses,
        "rain_observed": round(observed_rain, 3),
        "p50_ms": round(_percentile(elapsed, .50), 3),
        "p95_ms": round(_percentile(elapsed, .95), 3),
        "p99_ms": round(p99_ms, 6),
        "p99_under_3_ms": p99_ms < 3.,
        **({"internal_step": _internal_timings(internal)} if internal is not None else {}),
        "max_ms": round(elapsed[-1], 3),
        "budget_ms": round(budget_ms, 3),
        "over_budget": sum(sample > budget_ms for sample in elapsed),
        "roundtrip": True,
        "passed": p99_ms <= budget_ms and collision_misses == 0,
    }


def _exercise_exploration(process, save_path, *, modules, rain=0.):
    origin = [64., 100., 64.]
    start = _start_configured(process, modules, seed=SEED, position=origin)
    initial_window = set(map(tuple, start["active_chunks"]))
    _request(process, "save", path=str(save_path))
    initial_bytes = save_path.stat().st_size
    elapsed = []
    return_crossings = []
    collision_misses = 0
    outbound_records = None
    outbound_bytes = None
    current = start["current_chunk"]
    actions = [{"kind": "weather", "vector": [rain, 0., 0.]}] if rain else []
    for heading in (1., -1., 1.):
        for _ in range(SAMPLES):
            begin = perf_counter()
            state = _request(process, "step", actions=[*actions,
                {"kind": "waypoint", "target": "player", "vector": [heading, 0., 0.], "amount": 55.},
            ])
            actions = []
            milliseconds = 1000 * (perf_counter() - begin)
            elapsed.append(milliseconds)
            collision_misses += not state["collision_prefetched"]
            if heading < 0 and current != state["current_chunk"]:
                return_crossings.append(milliseconds)
            current = state["current_chunk"]
        if outbound_records is None:
            _request(process, "save", path=str(save_path))
            outbound_bytes = save_path.stat().st_size
            outbound_records = _streaming_records(save_path)

    if not return_crossings or not initial_window - set(map(tuple, state["active_chunks"])):
        raise RuntimeError("探索路线未越过初始活动窗或回到旧区块")
    _request(process, "save", path=str(save_path))
    final_bytes = save_path.stat().st_size
    retained = _streaming_records(save_path)
    begin = perf_counter()
    returned = _request(process, "teleport", position=origin)
    teleport_ms = 1000 * (perf_counter() - begin)
    if returned["player"]["pos"] != origin:
        raise RuntimeError("探索路线传送后没有回到起点")
    observed_rain = returned["ambient"]["rain"]
    surface_wetness = returned["surface"]["wetness"]
    return {
        "steps": len(elapsed),
        "initial_save_bytes": initial_bytes,
        "outbound_save_bytes": outbound_bytes,
        "outbound_records": outbound_records,
        "final_save_bytes": final_bytes,
        "retained_records": retained,
        "return_rain": round(observed_rain, 3),
        "return_surface_wetness": round(surface_wetness, 3),
        "return_crossings": len(return_crossings),
        "max_return_crossing_ms": round(max(return_crossings), 3),
        "return_teleport_ms": round(teleport_ms, 3),
        "p99_ms": round(_percentile(sorted(elapsed), .99), 3),
        "max_ms": round(max(elapsed), 3),
        "collision_prefetch_misses": collision_misses,
        "passed": sum(outbound_records.values()) == sum(retained.values()) == 0 and collision_misses == 0
                  and abs(observed_rain - rain) < .01 and (not rain or surface_wetness > 0.)
                  and _percentile(sorted(elapsed), .99) < 1000 / TICK_RATE
                  and max(return_crossings) < 1000 / TICK_RATE and teleport_ms < 100.,
    }


def _return_distance(meters, speed, tick_rate):
    return ceil(meters * tick_rate / speed)


def _exercise_long_return(process, save_path, modules, *, measure_internal=False):
    origin = [64., 100., 64.]
    start = _start_configured(process, modules, seed=SEED, position=origin)
    speed = 55.
    steps = _return_distance(5_000., speed, start["tick_rate"])
    p99, internal, farthest, crossings, collision_misses = [], [], 0., 0, 0
    current = start["current_chunk"]
    for heading in (1., -1.):
        timings = []
        server_timings = [] if measure_internal else None
        for _ in range(steps):
            before = perf_counter()
            state = _request(process, "step", timings=server_timings, actions=[
                {"kind": "waypoint", "target": "player", "vector": [heading, 0., 0.], "amount": speed},
            ])
            timings.append(1000 * (perf_counter() - before))
            collision_misses += not state["collision_prefetched"]
            crossings += state["current_chunk"] != current
            current = state["current_chunk"]
        p99.append(_percentile(sorted(timings), .99))
        if server_timings is not None:
            internal.append(_internal_timings(server_timings))
        if heading > 0.:
            farthest = dist(origin, state["player"]["pos"])
            _request(process, "save", path=str(save_path))
            loaded = _request(process, "load", path=str(save_path))
            if any(loaded[key] != state[key] for key in ("tick", "player", "modules")):
                raise RuntimeError("掉头前读档未恢复位置、时钟与后端配置")
    home_error = dist(origin, state["player"]["pos"])
    return {
        "steps": steps * 2,
        "outbound_m": round(farthest, 6),
        "return_error_m": round(home_error, 6),
        "boundary_crossings": crossings,
        "collision_prefetch_misses": collision_misses,
        "outbound_p99_ms": round(p99[0], 6),
        "return_p99_ms": round(p99[1], 6),
        "p99_under_3_ms": max(p99) < 3.,
        **({"outbound_internal_step": internal[0], "return_internal_step": internal[1]} if internal else {}),
        "passed": farthest >= 5_000. and home_error < .01 and crossings > 0 and collision_misses == 0,
    }


def _streaming_records(save_path):
    records = json.loads(save_path.read_text(encoding="utf-8"))["records"]
    return {field: len(records[field]) for field in ("offscreen", "replay_neighbors", "actions")}


def main():
    parser = argparse.ArgumentParser(description="实测世界服务的单步延迟")
    parser.add_argument("--stage-c-checkpoint", type=Path)
    parser.add_argument("--checkpoint", action="append", default=[], metavar="STAGE:NAME=FILE")
    parser.add_argument("--environment-device", choices=("cpu", "gpu"))
    parser.add_argument("--route-only", action="store_true")
    parser.add_argument("--return-five-km", action="store_true")
    parser.add_argument("--measure-internal", action="store_true", help="同时记录服务内部整步耗时")
    parser.add_argument("--require-p99-under-3", action="store_true",
                        help="单步 P99 达到或超过 3 毫秒时返回失败")
    args = parser.parse_args()
    checkpoints = [*args.checkpoint]
    if args.stage_c_checkpoint:
        checkpoints.append(f"C:measured={args.stage_c_checkpoint}")
    modules = {}
    command = [sys.executable, "-m", "worldmodel.runtime.service"]
    if args.measure_internal:
        command.append("--step-timings")
    if args.environment_device is not None:
        command.extend(("--environment-device", args.environment_device))
    for checkpoint in checkpoints:
        public, valid, _ = checkpoint.partition("=")
        stage, splitter, name = public.partition(":")
        if not valid or not splitter or not name or stage not in ("A", "B", "C", "G", "T") or stage in modules:
            parser.error("每个阶段指定一份权重，使用 STAGE:NAME=FILE 格式")
        command.extend(("--checkpoint", checkpoint))
        modules[stage] = name
    with TemporaryDirectory() as directory, subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        encoding="utf-8",
    ) as process:
        try:
            report = _exercise(process, Path(directory) / "世界存档.json", modules=modules,
                               measure_internal=args.measure_internal)
            report["selected_modules"] = modules
            report["stage_c"] = modules.get("C", "reference")
            if args.return_five_km:
                long_return = _exercise_long_return(process, Path(directory) / "远程存档.json", modules,
                                                   measure_internal=args.measure_internal)
                report["return_five_km"] = long_return
                report["passed"] = report["passed"] and long_return["passed"]
                report["p99_under_3_ms"] = report["p99_under_3_ms"] and long_return["p99_under_3_ms"]
            if not args.route_only:
                exploration = _exercise_exploration(process, Path(directory) / "探索存档.json", modules=modules)
                rainy = _exercise_exploration(process, Path(directory) / "雨天探索存档.json", modules=modules, rain=.6)
                report["exploration"] = exploration
                report["rainy_exploration"] = rainy
                report["passed"] = report["passed"] and exploration["passed"] and rainy["passed"]
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                raise
        if process.returncode:
            raise RuntimeError(f"服务异常退出，返回码 {process.returncode}")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(not report["passed"] or (args.require_p99_under_3 and not report["p99_under_3_ms"]))


if __name__ == "__main__":
    raise SystemExit(main())
