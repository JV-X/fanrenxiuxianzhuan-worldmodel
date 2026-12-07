"""在独立开发工况复查气象、烟柱与服务耗时。"""

import argparse
import json
from collections import defaultdict
from contextlib import ExitStack
from math import hypot
from pathlib import Path
from time import perf_counter_ns
from unittest.mock import patch

import numpy as np

from worldmodel.exams.leakage import audit_against_frozen
from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.ml.eval_suite import latency_ms
from worldmodel.ml.model_stage_a import StageAModel
from worldmodel.runtime.self_test import _actions
from worldmodel.runtime.service import SimulationService
from worldmodel.schema.protocol import Action, StepContext
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim import stage_a_environment as reference

ROUTE_SEED = seed_for(SeedPool.DEVELOPMENT, 8_550_100)
SCENES = ("open", "ridge", "channel", "smoke", "wet_fog", "manageable_rain")


def _advance(operator, world, ticks, *actions):
    strikes = 0
    for i in range(ticks):
        world.tick += 1
        ctx = StepContext(actions=actions if i == 0 else ())
        operator(world, ctx)
        strikes += len(ctx.lightning)
    return strikes


def _scene_world(kind):
    seed = seed_for(SeedPool.DEVELOPMENT, 8_550_000 + SCENES.index(kind))
    world = WorldState(WorldKey(seed), flat_ground=0.)
    chunk = world.chunk((0, 0))
    if kind == "ridge":
        world.add(Entity("boulder", "rock", (48., 9., 68.), half=(5., 9., 14.), static=True))
    if kind == "channel":
        world.add(Entity("south_bank", "rock", (67., 7., 48.), half=(28., 7., 3.), static=True))
        world.add(Entity("north_bank", "rock", (67., 7., 75.), half=(27., 7., 4.), static=True))
    return world, chunk


def _center(chunk):
    xy = np.arange(chunk.smoke.shape[-1]) * 8 + 4
    mass = chunk.smoke.sum()
    if mass == 0.:
        return 0., 0.
    return (float((chunk.smoke * xy).sum() / mass),
            float((chunk.smoke * xy[None, :, None]).sum() / mass))


def behaviors(operator):
    metrics = {}
    for kind in SCENES:
        world, chunk = _scene_world(kind)
        point = (60., 2., 60.)
        if kind in ("open", "ridge", "channel"):
            _advance(operator, world, 110, Action("wind", vector=(14.5, 0., 0.)))
            metrics[f"{kind}_speed"] = hypot(*world.ambient(point).wind)
        if kind == "ridge":
            metrics["wind_deflection"] = hypot(*world.ambient((36., 2., 68.)).wind[1:])
        if kind == "smoke":
            _advance(operator, world, 85, Action("wind", vector=(14.5, 0., 0.)))
            reference.add_smoke(world, point, 1.)
            _advance(operator, world, 30)
            a = _center(chunk)
            metrics["smoke_rise"] = float(chunk.smoke[2].sum())
            _advance(operator, world, 48, Action("wind", vector=(0., 0., 15.5)))
            b = _center(chunk)
            metrics["smoke_shift"] = b[0] - a[0], b[1] - a[1]
        if kind == "wet_fog":
            chunk.base_temp = 13.
            chunk.base_humidity = .83
            chunk.humidity.fill(.91)
            chunk.water_depth[12:19, 12:22] = .8
            _advance(operator, world, 220, Action("wind", vector=(0., 0., 0.)))
            metrics["pond_fog"] = world.ambient(point).fog
            _advance(operator, world, 285, Action("wind", vector=(10., 0., 0.)))
            metrics["windy_fog"] = world.ambient(point).fog
        if kind == "manageable_rain":
            metrics["ordinary_rain_strikes"] = _advance(operator, world, 1000, Action("weather", vector=(.62, 0., 0.)))
            metrics["ordinary_rain"] = world.ambient(point).rain
    checks = {
        "ridge_shelter": metrics["ridge_speed"] < metrics["open_speed"] * .4,
        "corridor_acceleration": metrics["channel_speed"] > metrics["open_speed"] * 1.18,
        "wind_deflection": metrics["wind_deflection"] > 1.,
        "smoke_rose": metrics["smoke_rise"] > .02,
        "smoke_turn_within_2s": metrics["smoke_shift"][1] > 2. * metrics["smoke_shift"][0] > 0.,
        "pond_fog_clears_in_wind": metrics["pond_fog"] > .2 and metrics["windy_fog"] < .10,
        "ordinary_rain_no_lightning": metrics["ordinary_rain_strikes"] == 0 and abs(metrics["ordinary_rain"] - .62) <= .02,
    }
    return {"passed": all(checks.values()), "checks": checks, "metrics": metrics}


def day_temperature(operator):
    cases = []
    for index, (cycle, ground, base) in enumerate(((286, -10., 13.5), (638, 87., 24.5), (382, 0., 17.))):
        seed = seed_for(SeedPool.DEVELOPMENT, 8_870_000 + index)
        world = WorldState(WorldKey(seed), flat_ground=ground)
        world.day_ticks = cycle
        chunk = world.chunk((0, 0))
        chunk.base_temp = base
        point = (44., ground + 2., 52.)
        cold = (92., ground + 500., 52.)
        bottom = (92., ground + 2., 52.)
        temperatures = []
        light = []
        for tick in range(cycle + 1):
            world.tick = tick
            operator(world, StepContext())
            sample = world.ambient(point)
            temperatures.append(sample.temp)
            light.append(sample.light)
        cases.append({
            "seed": seed, "range_c": max(temperatures) - min(temperatures),
            "cycle_start_end_c": abs(temperatures[0] - temperatures[-1]),
            "altitude_difference_c": world.ambient(bottom).temp - world.ambient(cold).temp,
            "light_min": min(light), "light_max": max(light),
        })
    passed = all(
        abs(row["range_c"] - 8.) < .01 and row["cycle_start_end_c"] < .005
        and abs(row["altitude_difference_c"] - 3.) < .02
        and row["light_min"] == .05 and row["light_max"] == 1.
        for row in cases
    )
    return {"passed": passed, "cases": cases}


def speed(operator, *, profile=False):
    phase = []
    ticks = []
    subtotals = defaultdict(int)
    profiles = defaultdict(list)

    def timed(*args):
        started = perf_counter_ns()
        operator(*args)
        phase.append(perf_counter_ns() - started)

    def measured(part, call):
        def measure(*args, **kwargs):
            started = perf_counter_ns()
            result = call(*args, **kwargs)
            subtotals[part] += perf_counter_ns() - started
            return result

        return measure

    if hasattr(operator, "refresh"):
        timed.refresh = measured("streaming_refresh", operator.refresh) if profile else operator.refresh
    service = SimulationService(backends={"A": {"measured": timed}})
    with ExitStack() as session:
        if profile:
            from worldmodel.ml import model_stage_a
            from worldmodel.sim.environment_geometry import AirGeometry

            if operator.native is not None:
                session.enter_context(patch.object(
                    operator.native, "collect", measured("inputs_including_geometry", operator.native.collect),
                ))
                session.enter_context(patch.object(
                    operator.native, "publish", measured("output_projection_and_copy", operator.native.publish),
                ))
            session.enter_context(patch.object(AirGeometry, "sync", measured("geometry_sync", AirGeometry.sync)))
            session.enter_context(patch.object(
                model_stage_a, "_fill_fields", measured("inputs_including_geometry", model_stage_a._fill_fields),
            ))
            session.enter_context(patch.object(
                model_stage_a, "_geometry_inputs", measured("geometry_fetch", model_stage_a._geometry_inputs),
            ))
            session.enter_context(patch.object(
                model_stage_a, "_write_fields", measured("output_projection_and_copy", model_stage_a._write_fields),
            ))
            session.enter_context(patch.object(
                operator.fields, "experts", measured("network_with_synchronization", operator.fields.experts),
            ))
            session.enter_context(patch.object(
                operator.fields, "_add_weather", measured("learned_auxiliary_outputs", operator.fields._add_weather),
            ))
            if operator.fields.fused is not None:
                session.enter_context(patch.object(
                    operator.fields, "fused", measured("fused_network_with_synchronization", operator.fields.fused),
                ))
            transport = operator.smoke

            def traced_transport(world, field, *args, **kwargs):
                return measured(f"transport_{field}", transport)(world, field, *args, **kwargs)

            session.enter_context(patch.object(operator, "smoke", traced_transport))
        try:
            service.start({"seed": ROUTE_SEED})
            service.switch_module({"stage": "A", "backend": "measured"})
            for tick in range(1, 241):
                subtotals.clear()
                started = perf_counter_ns()
                service.step({"actions": _actions(tick)})
                ticks.append(perf_counter_ns() - started)
                if profile:
                    for part in ("inputs_including_geometry", "geometry_fetch", "geometry_sync",
                                 "output_projection_and_copy",
                                 "network_with_synchronization", "learned_auxiliary_outputs",
                                 "fused_network_with_synchronization", "transport_fog",
                                 "transport_smoke", "streaming_refresh"):
                        profiles[part].append(subtotals[part])
        finally:
            service.close()
    measurements = {"stage_a": latency_ms(phase), "service_step": latency_ms(ticks)}
    if profile:
        measurements["measurement_notes"] = (
            "输入包含相同一帧的几何材质取样，刷新包含新加载块的输入和发布；这些列彼此有重叠。"
            "整步只含服务内推进，不含快照或网络传输。"
        )
        measurements["parts_per_step"] = {
            part: {**latency_ms(elapsed), "nonzero_steps": sum(value > 0 for value in elapsed)}
            for part, elapsed in profiles.items()
        }
    return measurements


def main():
    import mlx.core as mx

    parser = argparse.ArgumentParser(description="复跑阶段 A 独立开发和服务计时")
    parser.add_argument("--weights", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--device", choices=("cpu", "gpu"), default="cpu")
    parser.add_argument("--speed-only", action="store_true")
    parser.add_argument("--temperature-only", action="store_true")
    parser.add_argument("--profile", action="store_true", help="分段量测一轮 25 区块服务路线")
    args = parser.parse_args()
    model = StageAModel.load(args.weights, device=getattr(mx, args.device))
    audit = audit_against_frozen([
        {"seed": seed_for(SeedPool.TRAINING, 8_200_000), "split": "training", "layout_family": "stage-a-training-field"},
        *({"seed": seed_for(SeedPool.DEVELOPMENT, 8_550_000 + i), "split": "development",
           "layout_family": f"stage-a-qualification-{kind}"} for i, kind in enumerate(SCENES)),
        {"seed": ROUTE_SEED, "split": "development", "layout_family": "stage-a-qualification-route"},
        *({"seed": seed_for(SeedPool.DEVELOPMENT, 8_870_000 + i), "split": "development",
           "layout_family": "stage-a-qualification-day"} for i in range(3)),
    ])
    result = {"audit": audit, "components": model.components, "device": args.device}
    if not args.temperature_only:
        result.update(speed=speed(model, profile=args.profile), reference_speed=speed(reference.step))
    if not args.speed_only:
        result["temperature"] = day_temperature(model)
        result["temperature_reference"] = day_temperature(reference.step)
        if not args.temperature_only:
            result["candidate"] = behaviors(model)
            result["reference"] = behaviors(reference.step)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
