"""用独立样本学习静水冻融速度，并打包为离屏权重。"""

import argparse
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np
from safetensors import safe_open
from safetensors.numpy import save_file

from worldmodel.exams.m2_grader import audit_isolation, m2_seed_for
from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.ml.model_timeskip_t import FORMAT, TimeInput, TimeSkipModel, climate_features
from worldmodel.ml.model_timeskip_t_eval import scene
from worldmodel.ml.timeskip_ice import IcePath, TEMPERATURES_C, WEIGHT_FORMAT, sample_path, sun_height, temperature_basis
from worldmodel.schema.protocol import StepContext
from worldmodel.schema.units import AIR_CELLS, DAY_TICKS, SURFACE_CELLS, TICK_RATE
from worldmodel.schema.world_state import WorldKey, WorldState


SPANS_S = (2, 12, 45, 120, 300, 600)
TRAIN_SEED = 4_472_100
VALIDATION_SEED = 4_472_200
ROUTES = (("cold_pond", 4_400_000, (300, 420, 600, 720)), ("cooling_pond", 4_413_300, (600,)))
_ASSETS = Path(__file__).resolve().parents[2] / "assets"


@dataclass(frozen=True)
class IceTimeInput(TimeInput):
    wet_rows: np.ndarray
    air_path: np.ndarray
    seconds: np.ndarray


class IceExperimentModel(TimeSkipModel):
    """只在开发路线中替换静水冰厚预测。"""

    @classmethod
    def load(cls, path, *, ice_weights):
        instance = super().load(path)
        instance.experimental_ice_path = IcePath.load(ice_weights)
        return instance

    def advance_gap(self, world, records, requested_end):
        self.clock = world.tick, world.day_ticks
        return super().advance_gap(world, records, requested_end)

    def _temperature_slope(self, chunk):
        return climate_features(chunk) @ self.climate

    def _surface_inputs(self, chunk, duration, thermal):
        surface = super()._surface_inputs(chunk, duration, thermal)
        if surface is None or self.climate is None:
            return surface
        raw, indices = surface
        still_water = (raw.condition[:, 2] > 1e-5) & (raw.condition[:, 3] == 0.)
        if not still_water.any():
            return surface
        rows = np.flatnonzero(still_water)
        start, day_ticks = self.clock
        times, seconds = sample_path(start, start + duration)
        phase = sun_height(times, day_ticks) - sun_height(start, day_ticks)
        resolution = SURFACE_CELLS // AIR_CELLS
        slope = self._temperature_slope(chunk)[1]
        slope = slope[tuple(axis[rows] // resolution for axis in indices)]
        path = raw.condition[rows, 0, None] + slope[:, None] * phase
        covered = (path.min(axis=1) >= TEMPERATURES_C[0]) & (path.max(axis=1) <= TEMPERATURES_C[-1])
        return IceTimeInput(raw.state, raw.condition, raw.ticks, rows[covered], path[covered], seconds), indices

    def _predict(self, network, raw, kind):
        predicted = super()._predict(network, raw, kind)
        if isinstance(raw, IceTimeInput):
            rows = raw.wet_rows
            predicted[rows, 1] = self.experimental_ice_path.advance(
                raw.state[rows, 1], raw.condition[rows, 2], raw.air_path, raw.seconds,
            )
        return predicted


@dataclass(frozen=True)
class Span:
    seconds: int
    air_path: np.ndarray
    durations: np.ndarray
    initial: np.ndarray
    terminal: np.ndarray
    depth: np.ndarray
    interior: np.ndarray


def sample_pond(seed, index):
    from worldmodel.sim.stage_c_water import move_water

    rng = np.random.default_rng(seed)
    world = WorldState(WorldKey(seed), flat_ground=0.)
    chunk = world.chunk((11 - index, -6 - index))
    depth = chunk.water_depth
    depth[:] = rng.uniform(.025, 2.4, depth.shape)
    depth[rng.random(depth.shape) < .35] = 0.
    chunk.base_water_depth[:] = depth
    chunk.ice[:] = depth * rng.uniform(0., 1., depth.shape)
    chunk.water_temp[:] = rng.uniform(-5., 25., depth.shape)
    wet_cells = np.argwhere(depth > 0.)
    rows, cols = wet_cells[rng.choice(len(wet_cells), size=64, replace=False)].T
    surface_rows = rows, cols
    air_rows = rows // (SURFACE_CELLS // AIR_CELLS), cols // (SURFACE_CELLS // AIR_CELLS)
    cell_depth = depth[surface_rows].copy()

    horizon = 720 * TICK_RATE
    clock = int(rng.integers(DAY_TICKS))
    base = rng.uniform(-19., 19., (AIR_CELLS, AIR_CELLS))
    gain = rng.uniform(.4, 5., base.shape)
    drift = rng.uniform(-5., 5., base.shape)

    def air(ticks):
        ticks = np.asarray(ticks)[..., None, None]
        return base + gain * sun_height(clock + ticks, DAY_TICKS) + drift * (ticks / horizon)

    windows = [
        (length, start, start + length * TICK_RATE)
        for length in SPANS_S
        for start in rng.integers(0, horizon - length * TICK_RATE + 1, size=4)
    ]
    checkpoints = {tick for _, start, end in windows for tick in (start, end)}
    observed = {}
    bound_visits = np.zeros(len(rows), dtype=int)

    def observe(tick):
        ice = chunk.ice[surface_rows]
        bound_visits[:] += (ice < 1e-8) | (ice > cell_depth - 1e-8)
        if tick in checkpoints:
            observed[tick] = ice, bound_visits.copy()

    context = StepContext()
    observe(0)
    for tick in range(1, horizon + 1):
        world.tick = tick
        chunk.temp[1] = air(tick)
        move_water(world, context)
        observe(tick)
    for length, start, end in windows:
        times, durations = sample_path(start, end)
        path = air(times)[:, air_rows[0], air_rows[1]].T
        initial, visits_at_start = observed[start]
        terminal, visits_at_end = observed[end]
        yield Span(length, path, durations, initial, terminal, cell_depth, visits_at_start == visits_at_end)


def fit_ponds(markers):
    inputs, targets = [], []
    for index, marker in enumerate(markers):
        for span in sample_pond(marker["seed"], index):
            eligible = span.interior
            basis = temperature_basis(span.air_path[eligible])
            features = np.average(basis, axis=1, weights=span.durations)
            inputs.append(features)
            targets.append((span.terminal[eligible] - span.initial[eligible]) / span.seconds)
    return IcePath.fit(np.concatenate(inputs), np.concatenate(targets)), sum(map(len, targets))


def check_ponds(model, markers):
    errors = {seconds: [] for seconds in SPANS_S}
    for index, marker in enumerate(markers):
        for span in sample_pond(marker["seed"], index + 19):
            complete = model.advance(span.initial, span.depth, span.air_path, span.durations)
            errors[span.seconds].extend(abs(complete - span.terminal) * 100.)
    return {seconds: {"samples": len(error), "mean_error_cm": float(np.mean(error)),
                      "max_error_cm": max(error)} for seconds, error in errors.items()}


def compare(base, candidate):
    for case, index, horizons in ROUTES:
        seed = seed_for(SeedPool.DEVELOPMENT, index)
        for seconds in horizons:
            present = scene(seed, case, seconds * TICK_RATE, "present", None, include_ice_grid=True)
            routes = {}
            for route in ("away", "split"):
                routes[route] = {
                    label: scene(seed, case, seconds * TICK_RATE, route, model, include_ice_grid=True)
                    for label, model in (("old", base), ("candidate", candidate))
                }
                for states in routes[route].values():
                    states["max_grid_error_cm"] = float(
                        np.max(abs(np.asarray(states["surface_ice_grid"]) - present["surface_ice_grid"])) * 100.
                    )
                    if route == "split":
                        states["midpoint_max_grid_error_cm"] = float(
                            np.max(abs(np.asarray(states["midpoint_ice_grid"]) - present["midpoint_ice_grid"])) * 100.
                        )
            yield {"case": case, "seed": seed, "seconds": seconds, "present": present, "departures": routes}


def package_checkpoint(baseline, calibration, output):
    baseline, calibration, output = (Path(path).resolve() for path in (baseline, calibration, output))
    if output in (baseline, calibration):
        raise ValueError('输出须使用独立的离屏权重路径')
    with safe_open(baseline, framework='numpy') as checkpoint:
        metadata = checkpoint.metadata()
        if (metadata or {}).get('format') != FORMAT or 'ice_path.rates' in checkpoint.keys():
            raise ValueError('需要尚未加入静水校准的同版本离屏权重')
        tensors = {name: checkpoint.get_tensor(name) for name in checkpoint.keys()}
    tensors['ice_path.rates'] = IcePath.load(calibration).rates
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=output.parent, suffix='.safetensors', delete=False) as temporary:
        scratch = Path(temporary.name)
    try:
        save_file(tensors, scratch, metadata=metadata)
        TimeSkipModel.load(scratch)
        scratch.replace(output)
    finally:
        scratch.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument('--package-ice', type=Path, help='将已训练的静水冰厚权重加入正式 T 检查点；输出为文件')
    args = parser.parse_args()
    destination = args.output.resolve()
    if not destination.is_relative_to(_ASSETS) or destination == _ASSETS:
        parser.error("权重或报告须写入 assets/ 下的独立路径")
    if args.package_ice is not None:
        try:
            package_checkpoint(args.baseline, args.package_ice, destination)
        except (OSError, ValueError) as error:
            parser.error(str(error))
        return
    try:
        baseline_digest = sha256(args.baseline.read_bytes()).hexdigest()
        baseline = TimeSkipModel.load(args.baseline)
        destination.mkdir(parents=True)
    except (OSError, ValueError) as error:
        parser.error(str(error))

    def markers(split, start, count):
        return [{"seed": m2_seed_for(split, start + index), "split": split,
                 "layout_family": f"m2-static-ice-{split}-{index}"} for index in range(count)]

    train = markers("training", TRAIN_SEED, 6)
    dev = markers("development", VALIDATION_SEED, 3)
    route_markers = [
        {"seed": seed_for(SeedPool.DEVELOPMENT, index), "split": "development",
         "layout_family": f"timeskip-route-{case}"} for case, index, _ in ROUTES
    ]
    audit = audit_isolation([*train, *dev], m1_rows=route_markers)
    print(json.dumps({"isolation": audit}), flush=True)
    ice, learned_samples = fit_ponds(train)
    weight = destination / "ice-path.safetensors"
    save_file({"rates": ice.rates}, str(weight), metadata={"format": WEIGHT_FORMAT})
    print(json.dumps({"training_samples": learned_samples, "weight": str(weight)}), flush=True)
    candidate = IceExperimentModel.load(args.baseline, ice_weights=weight)
    checked = check_ponds(candidate.experimental_ice_path, dev)
    print(json.dumps({"independent_spans": checked}), flush=True)
    output = destination / "evaluation.json"
    digests = {"baseline_sha256": baseline_digest, "ice_path_sha256": sha256(weight.read_bytes()).hexdigest()}
    comparisons = []
    for result in compare(baseline, candidate):
        comparisons.append(result)
        summary = {name: {label: {"ice_cm": route["surface_ice_max"] * 100.,
                                  "max_grid_error_cm": route["max_grid_error_cm"]}
                          for label, route in routes.items()}
                   for name, routes in result["departures"].items()}
        print(json.dumps({"case": result["case"], "seconds": result["seconds"],
                          "present_cm": result["present"]["surface_ice_max"] * 100., **summary}), flush=True)
        output.write_text(json.dumps({"isolation": audit, "training_samples": learned_samples,
                                      "weights": digests, "independent_spans": checked, "routes": comparisons},
                                     indent=2) + "\n",
                          encoding="utf-8")


if __name__ == "__main__":
    main()
