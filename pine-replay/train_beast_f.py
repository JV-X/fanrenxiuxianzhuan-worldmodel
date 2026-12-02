"""训练双灵兽状态转移，重载并导出长轨迹与回归成绩。"""

import argparse
from dataclasses import asdict
from itertools import pairwise
from math import dist
from pathlib import Path
from statistics import fmean

import mlx.core as mx

import beast_dynamics as beasts
import combat_dynamics as combat
import flight_dynamics as flight
import pine_dynamics as pine
from beast_f import BeastF
from beast_f_replay import build_beast_replay
from combat_f import CombatF
from simulate_replay import DEFAULT_SEED
from train_combat_f import evaluate as evaluate_combat
from train_flight_f import evaluate as evaluate_flight
from train_pine_f import evaluate as evaluate_pine
from train_pine_f import fit_increment, write_json


HERE = Path(__file__).resolve().parent
POSITION_LIMIT = 0.03
STATE_LIMIT = 0.025


def fit(cases: list[beasts.BeastCase], base: CombatF) -> BeastF:
    samples = {
        species: {"moves": [], "shifts": [], "healing": [], "stays": [], "starts": [], "durations": {}}
        for species in beasts.SPECIES
    }
    for case in cases:
        for previous, frame in pairwise(beasts.rollout(case, beasts.reference_step)):
            for species, row in samples.items():
                if frame.hit and species == "fox":
                    continue
                old, new = getattr(previous.state, species), getattr(frame.state, species)
                if 0.0 < new.injury < old.injury:
                    row["healing"].append(old.injury - new.injury)
                if old.phase == "patrol":
                    distance = beasts.patrol_distance(species, old)
                    if new.phase == "patrol":
                        shift = abs(new.position[0] - old.position[0])
                        if shift < distance - 1e-8:
                            row["moves"].append((1.0, -old.injury))
                            row["shifts"].append(shift)
                        row["stays"].append(distance)
                    else:
                        row["starts"].append(distance)
                elif new.phase != old.phase:
                    row["durations"].setdefault(old.phase, set()).add(old.age + 1)

    for species, row in samples.items():
        anchor = beasts.patrol_goal(species, 1)
        lower, upper = 0.0, 1.0
        for _ in range(22):
            distance = (lower + upper) / 2.0
            probe = beasts.Beast("probe", (anchor - distance, 0, 0), 1, 0.0)
            if beasts.reference_beast(species, probe).phase == "patrol":
                upper = distance
                row["stays"].append(distance)
            else:
                lower = distance
                row["starts"].append(distance)

    motions, healing, triggers, durations = [], [], [], []
    for row in samples.values():
        motions.append(fit_increment(row["moves"], row["shifts"]).tolist())
        healing.append(fmean(row["healing"]))
        triggers.append((max(row["starts"]) + min(row["stays"])) / 2.0)
        observed = [row["durations"][phase] for phase in beasts.PHASES[1:]]
        if any(len(ages) != 1 for ages in observed):
            raise ValueError("同类灵兽的阶段标签不一致")
        durations.append([next(iter(ages)) for ages in observed])
    return BeastF({
        **base.weights, "beast_motion": mx.array(motions), "beast_healing": mx.array(healing),
        "beast_trigger": mx.array(triggers), "beast_duration": mx.array(durations),
    })


def checkpoints(track: list) -> list[dict]:
    output = []
    for tick in (0, 132, beasts.LEAVE_TICK, 600, beasts.RETURN_TICK, beasts.FINAL_TICK):
        frame = track[tick]
        output.append({
            "tick": tick, "away": frame.action.away, "player_position": frame.state.player.position,
            "fox": asdict(frame.state.fox), "crow": asdict(frame.state.crow), "pine": asdict(frame.state.pine),
        })
    return output


def trace_events(track: list) -> dict:
    return {
        "hit": [tick for tick, frame in enumerate(track) if frame.hit],
        "interrupt": [tick for tick, frame in enumerate(track) if frame.interrupted],
        "pine": [(tick, frame.pine_event) for tick, frame in enumerate(track) if frame.pine_event],
    }


def evaluate(cases: list, references: dict, model: BeastF, *, mask_sword: bool = False) -> tuple[dict, dict]:
    rows, predictions = [], {}
    for case in cases:
        candidate = list(beasts.rollout(case, model.step, mask_sword=mask_sword))
        expected = references[case.case_id]
        predictions[case.case_id] = candidate
        paired = list(zip(candidate, expected, strict=True))
        position_error = max(
            dist(getattr(a.state, kind).position, getattr(b.state, kind).position)
            for a, b in paired for kind in (*beasts.SPECIES, "player")
        )
        injury_error = max(
            abs(getattr(a.state, kind).injury - getattr(b.state, kind).injury)
            for a, b in paired for kind in (*beasts.SPECIES, "player")
        )
        moisture_error = max(abs(a.state.pine.moisture - b.state.pine.moisture) for a, b in paired)
        heat_error = max(abs(a.state.pine.heat - b.state.pine.heat) for a, b in paired)
        phases_and_ids = all(
            tuple(getattr(left, attr) for attr in ("entity_id", "phase", "heading", "age"))
            == tuple(getattr(right, attr) for attr in ("entity_id", "phase", "heading", "age"))
            for a, b in paired for kind in beasts.SPECIES
            for left, right in [(getattr(a.state, kind), getattr(b.state, kind))]
        )
        tree_agrees = all(
            (a.state.pine.burning, a.state.pine.scorched) == (b.state.pine.burning, b.state.pine.scorched)
            for a, b in paired
        )
        actual, reference = trace_events(candidate), trace_events(expected)
        passed = (
            phases_and_ids and tree_agrees and actual == reference
            and position_error <= POSITION_LIMIT and max(injury_error, moisture_error) <= STATE_LIMIT
            and heat_error <= 0.10
        )
        rows.append({
            "case_id": case.case_id, "group": case.group, "passed": passed,
            "max_position_error_m": position_error, "max_injury_error": injury_error, "max_moisture_error": moisture_error,
            "max_pine_heat_error": heat_error, "phases_and_ids_agree": phases_and_ids, "tree_agrees": tree_agrees,
            "model_events": actual, "reference_events": reference,
            "model_checkpoints": checkpoints(candidate), "reference_checkpoints": checkpoints(expected),
        })
    return {"case_count": len(rows), "passed_count": sum(row["passed"] for row in rows), "cases": rows}, predictions


def regress(combat_model: CombatF) -> dict:
    scores = {}
    for name, module, evaluate_previous, model in (
        ("pine", pine, evaluate_pine, combat_model.flight.pine),
        ("flight", flight, evaluate_flight, combat_model.flight),
        ("combat", combat, evaluate_combat, combat_model),
    ):
        cases = module.held_cases()
        references = {case.case_id: list(module.rollout(case, module.reference_step)) for case in cases}
        report, _ = evaluate_previous(cases, references, model)
        rows = report["cases"]
        if name == "combat":
            by_input = {case.sample_key(): row["passed"] for case, row in zip(cases, rows, strict=True)}
            scores[name] = sum(by_input.values())
        else:
            scores[name] = report["passed_count"]
    return scores


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--count", type=int, default=192)
    parser.add_argument("--base-weights", type=Path, default=HERE / "combat_f_results/combat_f.safetensors")
    parser.add_argument("--output-dir", type=Path, default=HERE / "beast_f_results")
    parser.add_argument("--comparison", type=Path, default=HERE / "godot/data/beast_f_comparison.json")
    args = parser.parse_args()
    if args.count < 48:
        parser.error("--count 至少为 48，以覆盖双灵兽行为")
    train, held = beasts.training_cases(args.seed, args.count), beasts.held_cases()
    model = fit(train, CombatF.load(args.base_weights))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    path = args.output_dir / "beast_f.safetensors"
    model.save(path)
    model = BeastF.load(path)
    references = {case.case_id: list(beasts.rollout(case, beasts.reference_step)) for case in held}
    scored, predictions = evaluate(held, references, model)
    masked, _ = evaluate(held, references, model, mask_sword=True)
    regression = regress(model.combat)
    write_json(args.output_dir / "evaluation.json", {
        "seed": args.seed, "mlx_version": mx.__version__, "training_trajectories": len(train), "tick_rate": beasts.TICK_RATE,
        "limits": {"position_m": POSITION_LIMIT, "injury": STATE_LIMIT, "moisture": STATE_LIMIT, "heat": 0.10},
        "boundary_calibration_iterations": 22,
        "trained": scored, "masked_sword": masked, "regression": regression,
    })
    write_json(args.output_dir / "split.json", {
        "seed": args.seed, "train": [asdict(case) for case in train], "held": [asdict(case) for case in held],
    })
    write_json(args.comparison, build_beast_replay(references, predictions), compact=True)
    print(f"双灵兽留出 {scored['passed_count']}/{len(held)}，屏蔽剑气 {masked['passed_count']}/{len(held)}，回归 {regression}")
    print(f"训练 {len(train)} 条，权重在 {path}")


if __name__ == "__main__":
    main()
