"""测量开发热区的真实回访和水量漂移，单次开发结果不用于正式冻结。"""

from argparse import ArgumentParser
from hashlib import sha256
import json
from math import fsum
from pathlib import Path
from time import perf_counter_ns

import numpy as np

from worldmodel.exams import grader, m2_grader
from worldmodel.ml.eval_suite import latency_ms
from worldmodel.schema.protocol import Action
from worldmodel.schema.units import CHUNK_SIZE_M, SURFACE_CELL_M, TICK_RATE, chunk_at
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim.engine import Simulator

_HOME = (37, -29)
_DONOR = (_HOME[0] + 1, _HOME[1])
_LAYOUT = "m2-development-vented-wet-fire-seam"
_ASSETS = Path(__file__).resolve().parents[2] / "assets"
_PROTECTED_KINDS = {"ventilation_close", "ventilation_open", "ignition", "extinguish", "burnout", "fracture"}
_CHAMBER = "m2:wet-fire-chamber"
_FUEL = "m2:wet-fire-fuel"
_TENDER = "m2:wet-fire-tender"
_LOG = "m2:wet-fire-log"
_ROCK = "m2:wet-fire-rock"


def _point(x, y, z):
    return _HOME[0] * CHUNK_SIZE_M + x, y, _HOME[1] * CHUNK_SIZE_M + z


def _audit(seed):
    m1_groups = grader.load_manifest()["groups"]
    m2_papers = m2_grader.load_manifest(draft=True)["papers"]
    cases = [case for group in (*m1_groups, *m2_papers) for case in group["cases"]]
    if any(case["seed"] == seed or case["layout_family"] == _LAYOUT for case in cases):
        raise ValueError("开发热区的种子或布局与考卷重叠")
    return len(cases)


def _make_world(seed, *, stages, time_skip):
    world = WorldState(WorldKey(seed), flat_ground=0.)
    world.chunk(_HOME)
    world.chunk(_DONOR)
    world.add(Entity(_CHAMBER, "metal", _point(36., .5, 22.), kind="vented_container",
                     half=(.65, .55, .65), solid=False, static=True))
    world.add(Entity(_FUEL, "dry_wood", _point(36., .5, 22.), kind="fuel",
                     half=(.2, .2, .2), solid=False, static=True, container_id=_CHAMBER,
                     burning=True, fire_intensity=.85, temp=475., fuel=.45))
    world.add(Entity(_TENDER, "flesh", _point(35., .875, 22.), kind="character",
                     half=(.32, .875, .32), solid=False, static=True))
    world.add(Entity(_LOG, "dry_wood", _point(51., .5, 45.), static=True, fuel=.01))
    world.add(Entity(_ROCK, "rock", _point(92., .5, 71.), static=True, kind="trial_rock", integrity=.1, mass=95.))
    world.add(Entity("m2:wet-fire-rock-fuel", "dry_wood", _point(92., 1.2, 71.), kind="rock_fuel",
                     solid=False, static=True, attached_to=_ROCK, fuel=.1, temp=470., burning=True,
                     fire_intensity=.76, half=(.16, .08, .16)))
    world.add(Entity("m2:wet-fire-projectile", "rock", _point(63., 1.2, 71.), vel=(90., 0., 0.),
                     mass=100., half=(.28, .28, .28), kind="projectile"))
    return Simulator(world, stages=stages, time_skip=time_skip)


def _actions(ticks):
    water = Action("water", position=_point(130., .5, 86.), amount=32.)
    return {
        1: (water,),
        2: (Action("close_door", target=_CHAMBER, source=_TENDER),),
        15: (Action("open_door", target=_CHAMBER, source=_TENDER),),
        ticks // 2 + 2: (Action("fire", position=_point(47., .5, 45.), vector=(5., 0., 0.), amount=520.),),
        ticks * 3 // 4: (water,),
        ticks - min(ticks // 8, 5 * TICK_RATE): (water,),
    }


def _route(seed, ticks, mode, *, stages=None, time_skip=None):
    sim = _make_world(seed, stages=stages, time_skip=time_skip)
    world = sim.world
    schedule = _actions(ticks)
    return_samples = []
    simulated = dict(getattr(time_skip, "statistics", {}))

    def leave():
        sim.unload(_HOME)
        if _HOME in world.chunks or _HOME not in sim.records.offscreen:
            raise RuntimeError("目标热区未离屏")

    def restore():
        start = perf_counter_ns()
        sim.restore(_HOME)
        return_samples.append(perf_counter_ns() - start)

    sim.step()
    start_tick = world.tick
    if mode != "present":
        leave()
    for step in range(1, ticks + 1):
        sim.step(schedule.get(step, ()))
        if mode == "split" and step == ticks // 2:
            restore()
            leave()
    if mode != "present":
        restore()
    if world.tick - start_tick != ticks:
        raise RuntimeError("回访改变了主世界时钟")
    water_events = [event for event in sim.records.crossings if event.kind == "water"]
    inbound = [event for event in water_events if event.to_region == _HOME]
    water = world.chunks[_HOME].water_depth.copy()
    area = SURFACE_CELL_M ** 2
    outgoing = fsum(event.strength for event in water_events if event.from_region == _HOME) * area
    incoming = fsum(event.strength for event in inbound) * area
    return {
        "return_latency": latency_ms(return_samples),
        "incoming_water_events": len(inbound),
        "incoming_water_m3": incoming,
        "outgoing_water_m3": outgoing,
        "net_inflow_m3": incoming - outgoing,
        "target_water_m3": float(water.sum() * area),
        "target_entities": sorted(entity.id for entity in world.entities.values()
                                  if chunk_at(entity.pos[0], entity.pos[2]) == _HOME),
        "fire_events": sorted(key for key in sim.records.events if key[1] in _PROTECTED_KINDS),
        "tick": world.tick,
        "time_skip_steps": {name: time_skip.statistics[name] - count for name, count in simulated.items()},
    }, water


def evaluate(*, ticks=600 * TICK_RATE, seed_index=100_021, stages=None, time_skip=None):
    """复跑三种活动路径，保留离场时实际发生的相邻区来水。"""
    if type(ticks) is not int or ticks < 192:
        raise ValueError("热区试验至少需要 192 步，以覆盖燃尽和破碎")
    seed = m2_grader.m2_seed_for("development", seed_index)
    cases_checked = _audit(seed)
    routes, grids = {}, {}
    for mode in ("present", "away", "split"):
        # 在场路线独立使用参考阶段。候选仅用于两个回访对照。
        options = {} if mode == "present" else {"stages": stages, "time_skip": time_skip}
        routes[mode], grids[mode] = _route(seed, ticks, mode, **options)

    present = routes["present"]
    comparisons = {}
    for mode in ("away", "split"):
        route = routes[mode]
        comparisons[mode] = {
            "fire_event_identities_match": route["fire_events"] == present["fire_events"],
            "target_entity_ids_match": route["target_entities"] == present["target_entities"],
            "gross_inflow_difference_m3": route["incoming_water_m3"] - present["incoming_water_m3"],
            "gross_outflow_difference_m3": route["outgoing_water_m3"] - present["outgoing_water_m3"],
            "net_inflow_difference_m3": route["net_inflow_m3"] - present["net_inflow_m3"],
            "target_water_error_m3": route["target_water_m3"] - present["target_water_m3"],
            "maximum_depth_error_m": float(np.max(np.abs(grids[mode] - grids["present"]))),
        }
    return {"scope": "development", "seed": seed, "layout_family": _LAYOUT, "exam_cases_checked": cases_checked,
            "timing_scope": "每条路线的一次运行，计入区块回访，用于开发对照。",
            "incoming_water_scope": "流入目标区的累计毛水量，含先流出再回流的部分。",
            "ticks": ticks,
            "routes": routes, "comparison": comparisons}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=600)
    parser.add_argument("--seed-index", type=int, default=100_021)
    parser.add_argument("--timeskip", type=Path, help="显式传入离屏权重，其他阶段沿用参考")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        output = args.output.resolve() if args.output is not None else None
        if output is not None and (not output.is_relative_to(_ASSETS) or output == _ASSETS
                                   or (args.timeskip is not None and output == args.timeskip.resolve())):
            raise ValueError("开发报告须写到 assets/ 下的独立文件")
        time_skip = None
        if args.timeskip is not None:
            from worldmodel.ml.model_timeskip_t import TimeSkipModel

            weight_hash = sha256(args.timeskip.read_bytes()).hexdigest()
            time_skip = TimeSkipModel.load(args.timeskip)
        result = evaluate(ticks=args.seconds * TICK_RATE, seed_index=args.seed_index, time_skip=time_skip)
        if args.timeskip is not None:
            result["time_skip_weights_sha256"] = weight_hash
        report = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
        if output is not None:
            output.write_text(report + "\n", encoding="utf-8")
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(report)


if __name__ == "__main__":
    main()
