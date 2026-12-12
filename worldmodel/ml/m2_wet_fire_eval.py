"""测量开发热区的真实回访和水量漂移，单次开发结果不用于正式冻结。"""

from argparse import ArgumentParser
from dataclasses import asdict
from hashlib import sha256
import json
from math import fsum, isclose
from pathlib import Path
from time import perf_counter_ns

import numpy as np

from worldmodel.exams import grader, m2_grader
from worldmodel.ml.eval_suite import latency_ms
from worldmodel.schema.cultivation_ledger import CultivationLedger
from worldmodel.schema.ledger import WorldRecords
from worldmodel.schema.protocol import Action
from worldmodel.schema.units import CHUNK_SIZE_M, SURFACE_CELL_M, TICK_RATE, chunk_at
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim.engine import Simulator
from worldmodel.sim.stage_c_water import MIN_DEPTH
from worldmodel.sim.timeskip_ref import (
    _crossings_by_tick, _merge_replay, _prepare_replay, _readonly_targets, _run_replay_step,
)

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
_SURFACE_FIELDS = ("water_depth", "water_flow", "water_temp", "ice", "soil_wetness")


def _same_water_ledger(reference, candidate):
    return len(reference) == len(candidate) and all(
        left.key == right.key and left.position == right.position
        and isclose(left.strength, right.strength, rel_tol=1e-12, abs_tol=1e-15)
        for left, right in zip(reference, candidate, strict=True)
    )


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


def _wet_window(sim, actions=()):
    """开发对照。保留流水接缝两侧的整区，每个世界步同步结算。"""
    world = sim.world
    wet = {chunk_at(action.position[0], action.position[2]) for action in actions
           if action.kind == "water" and action.amount > 0. and action.position is not None}
    active = {_DONOR}
    donor = world.chunks[_DONOR]
    donor_wet = _DONOR in wet or np.any(donor.water_depth - donor.base_water_depth > MIN_DEPTH)
    for coord in ((_DONOR[0] + dx, _DONOR[1] + dz)
                  for dx, dz in ((-1, 0), (0, -1), (1, 0), (0, 1))):
        saved = sim.records.offscreen.get(coord)
        neighbor = world.chunks.get(coord) if saved is None else saved.chunk
        if (coord in world.chunks or saved is not None) and (
            donor_wet or coord in wet
            or (neighbor is not None and np.any(neighbor.water_depth - neighbor.base_water_depth > MIN_DEPTH))
        ):
            active.add(coord)
    return active


def _trim_window(sim):
    for coord in sorted(sim.world.chunks.keys() - _wet_window(sim)):
        sim.unload(coord, discard_clean=True)


class _ExactShadow:
    """仅用于固定开发热区。离场期间逐步预算，接缝过水前合回活动世界。"""

    def __init__(self, sim):
        self.saved = sim.records.offscreen[_HOME]
        self.world = _prepare_replay(sim.world, sim.records, _HOME, self.saved)
        self.replayed = set(self.world.chunks)
        self.records = WorldRecords(offscreen=_readonly_targets(sim.world, sim.records, self.replayed))
        self.origins = {key: chunk_at(entity.pos[0], entity.pos[2]) for key, entity in self.world.entities.items()}

    def advance(self, sim):
        tick = sim.world.tick
        if tick != self.world.tick + 1 or sim.records.pending_arrivals or sim.records.delivered_arrivals:
            raise ValueError("开发热区预算要求连续世界步和无延迟流水")
        crossings = _crossings_by_tick(sim.records, _HOME, self.replayed, self.world.tick, tick).get(tick, ())
        if any(at_start or event.kind == "entity" for event, at_start in crossings):
            raise ValueError("开发热区存在预算范围之外的跨区作用")
        _run_replay_step(self.world, self.records, self.replayed, sim.run_tick,
                         sim.records.actions_by_tick.get(tick, ()), crossings, lambda _: None)

    def merge(self, sim):
        if self.world.tick != sim.world.tick or self.saved is not sim.records.offscreen[_HOME]:
            raise ValueError("开发热区预算未追上世界时钟")
        if self.records.crossings:
            raise ValueError("离场热区在预算期间产生外溢流水")
        _merge_replay(sim.world, sim.records, _HOME, self.saved, self.world, self.records, self.origins, {})


def _route(seed, ticks, mode, *, stages=None, time_skip=None, streamed_water=False, exact_shadow=False):
    sim = _make_world(seed, stages=stages, time_skip=time_skip)
    world = sim.world
    schedule = _actions(ticks)
    return_samples = []
    rejoin_samples = []
    tick_samples = []
    resident_ticks = 0
    shadow_ticks = 0
    shadow = None
    away = False
    simulated = dict(getattr(time_skip, "statistics", {}))

    def trim_outside_window():
        nonlocal shadow
        _trim_window(sim)
        if exact_shadow and shadow is None and _HOME in sim.records.offscreen:
            shadow = _ExactShadow(sim)

    def restore_region(coord):
        nonlocal shadow
        if coord == _HOME and shadow is not None:
            shadow.merge(sim)
            shadow = None
        else:
            sim.restore(coord)

    def leave():
        nonlocal away
        away = True
        if streamed_water:
            trim_outside_window()
            return
        sim.unload(_HOME)
        if _HOME in world.chunks or _HOME not in sim.records.offscreen:
            raise RuntimeError("目标热区未离屏")

    def restore():
        nonlocal away
        start = perf_counter_ns()
        restore_region(_HOME)
        return_samples.append(perf_counter_ns() - start)
        away = False

    if streamed_water:
        sim.records.cultivation = CultivationLedger()

    sim.step()
    start_tick = world.tick
    if mode != "present":
        leave()
    for step in range(1, ticks + 1):
        start = perf_counter_ns()
        actions = schedule.get(step, ())
        if streamed_water and away and sim.records.offscreen:
            for coord in sorted(_wet_window(sim, actions) & sim.records.offscreen.keys()):
                rejoin_start = perf_counter_ns()
                restore_region(coord)
                rejoin_samples.append(perf_counter_ns() - rejoin_start)
        sim.step(actions)
        if streamed_water and away:
            resident_ticks += _HOME in world.chunks
            if shadow is not None:
                shadow.advance(sim)
                shadow_ticks += 1
            trim_outside_window()
        tick_samples.append(perf_counter_ns() - start)
        if mode == "split" and step == ticks // 2:
            restore()
            leave()
    if mode != "present":
        restore()
    if world.tick - start_tick != ticks:
        raise RuntimeError("回访改变了主世界时钟")
    water_events = [event for event in sim.records.crossings if event.kind == "water"]
    inbound = tuple(event for event in water_events if event.to_region == _HOME)
    outbound = tuple(event for event in water_events if event.from_region == _HOME)
    chunk = world.chunks[_HOME]
    surface = {name: getattr(chunk, name).copy() for name in _SURFACE_FIELDS}
    entities = {entity.id: asdict(entity) for entity in world.entities.values()
                if chunk_at(entity.pos[0], entity.pos[2]) == _HOME}
    area = SURFACE_CELL_M ** 2
    outgoing = fsum(event.strength for event in outbound) * area
    incoming = fsum(event.strength for event in inbound) * area
    return {
        "return_latency": latency_ms(return_samples),
        "seam_activation_latency": latency_ms(rejoin_samples),
        "active_tick_latency": latency_ms(tick_samples),
        "resident_ticks_while_away": resident_ticks,
        "exact_shadow_ticks": shadow_ticks,
        "incoming_water_events": len(inbound),
        "incoming_water_m3": incoming,
        "outgoing_water_m3": outgoing,
        "net_inflow_m3": incoming - outgoing,
        "target_water_m3": float(surface["water_depth"].sum() * area),
        "target_entities": sorted(entities),
        "fire_events": sorted(key for key in sim.records.events if key[1] in _PROTECTED_KINDS),
        "tick": world.tick,
        "time_skip_steps": {name: time_skip.statistics[name] - count for name, count in simulated.items()},
    }, surface, inbound, outbound, entities


def evaluate(*, ticks=600 * TICK_RATE, seed_index=100_021, stages=None, time_skip=None, streamed_water=False,
             exact_shadow=False):
    """复跑三种活动路径，保留离场时实际发生的相邻区来水。"""
    if type(ticks) is not int or ticks < 192:
        raise ValueError("热区试验至少需要 192 步，以覆盖燃尽和破碎")
    if exact_shadow and (not streamed_water or time_skip is not None):
        raise ValueError("热区精确预算仅与同步水网试验配合使用")
    seed = m2_grader.m2_seed_for("development", seed_index)
    cases_checked = _audit(seed)
    routes, grids, inbound, outbound, entities = {}, {}, {}, {}, {}
    for mode in ("present", "away", "split"):
        # 在场路线独立使用参考阶段。候选仅用于两个回访对照。
        options = {} if mode == "present" else {"stages": stages, "time_skip": time_skip}
        routes[mode], grids[mode], inbound[mode], outbound[mode], entities[mode] = _route(
            seed, ticks, mode, streamed_water=streamed_water, exact_shadow=exact_shadow, **options,
        )

    present = routes["present"]
    comparisons = {}
    for mode in ("away", "split"):
        route = routes[mode]
        field_errors = {name: float(np.max(np.abs(grids[mode][name] - grids["present"][name])))
                        for name in _SURFACE_FIELDS}
        comparisons[mode] = {
            "fire_event_identities_match": route["fire_events"] == present["fire_events"],
            "target_entity_ids_match": route["target_entities"] == present["target_entities"],
            "target_entity_state_matches": entities[mode] == entities["present"],
            "inbound_water_ledger_matches": _same_water_ledger(inbound["present"], inbound[mode]),
            "outbound_water_ledger_matches": _same_water_ledger(outbound["present"], outbound[mode]),
            "gross_inflow_difference_m3": route["incoming_water_m3"] - present["incoming_water_m3"],
            "gross_outflow_difference_m3": route["outgoing_water_m3"] - present["outgoing_water_m3"],
            "net_inflow_difference_m3": route["net_inflow_m3"] - present["net_inflow_m3"],
            "target_water_error_m3": route["target_water_m3"] - present["target_water_m3"],
            "maximum_depth_error_m": field_errors["water_depth"],
            "maximum_surface_field_errors": field_errors,
        }
    return {"scope": "development", "seed": seed, "layout_family": _LAYOUT, "exam_cases_checked": cases_checked,
            "streamed_water": streamed_water,
            "exact_shadow": exact_shadow,
            "timing_scope": "每条路线的一次运行，计入区块回访，用于开发对照。",
            "incoming_water_scope": "流入目标区的累计毛水量，含先流出再回流的部分。",
            "ticks": ticks,
            "routes": routes, "comparison": comparisons}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=600)
    parser.add_argument("--seed-index", type=int, default=100_021)
    parser.add_argument("--timeskip", type=Path, help="显式传入离屏权重，其他阶段沿用参考")
    parser.add_argument("--streamed-water", action="store_true", help="开发试验：保留接缝水网并计量整区驻留开销")
    parser.add_argument("--exact-shadow", action="store_true", help="开发试验：离场时同步预算参考影子")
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
        result = evaluate(ticks=args.seconds * TICK_RATE, seed_index=args.seed_index, time_skip=time_skip,
                          streamed_water=args.streamed_water, exact_shadow=args.exact_shadow)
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
