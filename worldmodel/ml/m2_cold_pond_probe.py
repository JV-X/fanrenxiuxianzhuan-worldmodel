"""在原冷潭题上定位邻区回放保护和水岸升温的影响。仅用于开发诊断。"""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter_ns
from unittest.mock import patch

from worldmodel.exams.m2_cases import run_case
from worldmodel.exams.m2_grader import load_manifest
from worldmodel.ml.backends import register_checkpoints
from worldmodel.ml.m2_ice_experiment import IceExperimentModel, IceTimeInput, sun_height
from worldmodel.runtime.service import SimulationService
from worldmodel.schema.units import chunk_at
from worldmodel.sim import timeskip_ref
from worldmodel.sim.stage_a_environment import _near_water

_CASE = "B-580"
_MODES = ("baseline", "omit-player-exact", "omit-player", "reference-air", "production")
_ASSETS = Path(__file__).resolve().parents[2] / "assets"


class ColdPondProbe(IceExperimentModel):
    def __call__(self, world, records, coord, run_tick):
        before = dict(self.statistics)
        self.ice_rows = []
        position = world.entities["player"].pos
        home = self.home
        crossings = records.entering(home, records.offscreen[coord].tick, world.tick)
        observed_player_regions = set()
        prepare = timeskip_ref._prepare_replay

        def prepare_shadow(world, records, coord, saved):
            shadow = prepare(world, records, coord, saved)
            player = shadow.entities.get("player")
            if self.mode == "baseline" or player is None:
                return shadow
            # 只操作原题的单个相邻玩家副本。该假设只用于对照实验。
            if (coord != home or chunk_at(player.pos[0], player.pos[2]) == home or crossings
                    or any(not entity.static or entity.burning or entity.attached_to or entity.container_id
                           or entity.support_parent for key, entity in shadow.entities.items() if key != "player")):
                raise ValueError("冷潭对照超出单个相邻玩家场景")
            del shadow.entities["player"]
            return shadow

        def exact(shadow, context):
            run_tick(shadow, context)
            player = shadow.entities.get("player")
            if player is not None:
                observed_player_regions.add(chunk_at(player.pos[0], player.pos[2]))

        start = perf_counter_ns()
        with patch.object(timeskip_ref, "_prepare_replay", prepare_shadow):
            chunk = super().__call__(world, records, coord, exact)
        self.returns.append({
            "coord": coord, "tick": world.tick, "player_position": position,
            "milliseconds": (perf_counter_ns() - start) / 1e6,
            "steps": {key: count - before[key] for key, count in self.statistics.items()},
            "ice_rows_by_segment": self.ice_rows,
            "exact_player_regions": sorted(observed_player_regions),
        })
        return chunk

    def advance_gap(self, world, records, requested_end):
        if self.mode == "omit-player-exact":
            return False
        return super().advance_gap(world, records, requested_end)

    def _temperature_slope(self, chunk):
        if self.mode == "reference-air":
            return 4. * (1. - .28 * _near_water(chunk)) * (1. - .8 * chunk.roof)
        return super()._temperature_slope(chunk)

    def _climate_change(self, world, end):
        if self.mode != "reference-air":
            return super()._climate_change(world, end)
        phase = sun_height(end, world.day_ticks) - sun_height(world.tick, world.day_ticks)
        return {coord: self._temperature_slope(chunk) * phase for coord, chunk in world.chunks.items()}

    def _predict(self, network, raw, kind):
        result = super()._predict(network, raw, kind)
        if isinstance(raw, IceTimeInput):
            self.ice_rows.append(len(raw.wet_rows))
        return result


def _case():
    case = next(case for paper in load_manifest(draft=True)["papers"]
                for case in paper["cases"] if case["id"] == _CASE)
    if case["scenario"] != "timeskip_cold_pond":
        raise ValueError("冷潭原题的场景已变更")
    return case


def evaluate_production(weights):
    backends = register_checkpoints([f'T:pond={weights}'])
    model = backends['T']['pond']
    if model.ice_path is None:
        raise ValueError('正式验证需要包含静水冰厚校准的 T 权重')
    returns = []

    def timed_return(world, records, coord, run_tick):
        before = dict(model.statistics)
        start = perf_counter_ns()
        result = model(world, records, coord, run_tick)
        returns.append({'coord': coord, 'tick': world.tick, 'milliseconds': (perf_counter_ns() - start) / 1e6,
                        'steps': {key: count - before[key] for key, count in model.statistics.items()}})
        return result

    def service():
        return SimulationService(backends={'T': {'pond': timed_return}}, default_backends={'T': 'pond'})

    observed = run_case(_case(), service_factory=service)
    passed = (observed['pond_streamed_full_600_seconds'] and observed['pond_freezes_then_melts']
              and observed['pond_away_ice_absolute_error_m'] <= .01 and observed['pond_split_ice_absolute_error_m'] <= .01
              and len(returns) == 3 and all(item['steps']['learned_ice_ticks'] > 0 for item in returns))
    return {'case': _CASE, 'mode': 'production', 'observed': observed, 'returns': returns,
            'passed': passed, 'weights_sha256': sha256(weights.read_bytes()).hexdigest()}


def evaluate(weights, ice_weights, mode):
    if mode == 'production' and ice_weights is None:
        return evaluate_production(weights)
    if mode not in _MODES or mode == 'production' or ice_weights is None:
        raise ValueError('正式路线读取已打包的 T 权重，开发路线需要独立的冰厚权重')
    case = _case()
    model = ColdPondProbe.load(weights, ice_weights=ice_weights)
    model.returns = []
    model.mode = mode
    x, _, z = case["inputs"]["start"]["position"]
    model.home = chunk_at(x, z)

    def service():
        return SimulationService(backends={"T": {"cold-pond-probe": model}},
                                 default_backends={"T": "cold-pond-probe"})

    observed = run_case(case, service_factory=service)
    return {"case": _CASE, "mode": mode, "observed": observed, "returns": model.returns,
            "weights_sha256": sha256(weights.read_bytes()).hexdigest(),
            "ice_weights_sha256": sha256(ice_weights.read_bytes()).hexdigest()}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("weights", type=Path)
    parser.add_argument("ice_weights", type=Path, nargs='?')
    parser.add_argument("--mode", choices=_MODES, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        output = args.output.resolve() if args.output is not None else None
        sources = {path.resolve() for path in (args.weights, args.ice_weights) if path is not None}
        if output is not None and (not output.is_relative_to(_ASSETS) or output == _ASSETS
                                   or output in sources):
            raise ValueError("冷潭报告须写到 assets/ 下的独立文件")
        result = evaluate(args.weights, args.ice_weights, args.mode)
        report = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
        if output is not None:
            output.write_text(report + "\n", encoding="utf-8")
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(report)
    return int(not result.get('passed', True))


if __name__ == "__main__":
    raise SystemExit(main())
