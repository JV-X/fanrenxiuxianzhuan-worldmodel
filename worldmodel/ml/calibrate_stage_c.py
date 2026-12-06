"""用开发集保留在单步和连续接触中都有效的学习速率。"""

import argparse
import json
from pathlib import Path

import mlx.core as mx

from worldmodel.ml.contact_data import contact_traces
from worldmodel.ml.datasets import AuditedDataset
from worldmodel.ml.dev_stage_c import evaluate_thresholds
from worldmodel.ml.model_stage_c import ContactModel, StageCContact
from worldmodel.ml.train import assess, save_checkpoint


def supported_rates(report):
    if report["variant"] != "rates" or report["baseline_type"] != "rate_prior":
        raise ValueError("校准需要结构化接触速率模型和未学习速率对照")

    def improves(field):
        return (report["one_step"]["mae"][field] < report["baseline"]["mae"][field]
                and report["rollout"]["mae"][field] < report["rollout_baseline"]["mae"][field])

    heat = int(improves("temp") and improves("steam"))
    return int(improves("wetness")), heat, heat, int(improves("fire_intensity")), int(improves("surface_ice"))


def calibrate(checkpoint, manifests, output, device):
    if output.exists():
        raise FileExistsError(f"校准输出目录已存在：{output}")
    dataset = AuditedDataset(manifests)
    print(json.dumps(dataset.audit, ensure_ascii=False), flush=True)
    development = contact_traces(dataset, "development")
    with mx.stream(device):
        model = ContactModel.load(checkpoint, device=device)
        metrics = {
            "variant": model.variant,
            "baseline_type": "rate_prior",
            "baseline": assess(model, development, baseline="rate_prior"),
            "rollout_baseline": assess(model, development, baseline="rate_prior", rolled=True),
            "one_step": assess(model, development),
            "rollout": assess(model, development, rolled=True),
        }
        rates = supported_rates(metrics)
        model.set_learned_rates(rates)
        single, rolled = assess(model, development), assess(model, development, rolled=True)
        summary = {
            "audit": dataset.audit,
            "learned_rates": rates,
            "one_step": single,
            "rollout": rolled,
            "prior": metrics["baseline"],
            "rollout_prior": metrics["rollout_baseline"],
        }
        thresholds = evaluate_thresholds(StageCContact(model), dataset.rows("development", "Causal-MoE-F"))
    improved = (single["normalized_mae"] < metrics["baseline"]["normalized_mae"]
                and rolled["normalized_mae"] < metrics["rollout_baseline"]["normalized_mae"])
    output.mkdir(parents=True)
    save_checkpoint(model, output / "contact-c.safetensors")
    for filename, report in (("calibration.json", summary), ("development-thresholds.json", thresholds)):
        (output / filename).write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    print(json.dumps({
        "learned_rates": rates,
        "single": single["normalized_mae"],
        "rollout": rolled["normalized_mae"],
        "critical_accuracy": thresholds["combustion_first_accuracy"],
        "passed": improved and thresholds["passed"],
    }, ensure_ascii=False))
    return int(not (improved and thresholds["passed"]))


def main():
    parser = argparse.ArgumentParser(description="按开发集结果筛选阶段 C 的学习速率")
    parser.add_argument("manifests", nargs="+", type=Path)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--device", choices=("cpu", "gpu"), default="gpu")
    args = parser.parse_args()
    return calibrate(args.checkpoint, args.manifests, args.output, getattr(mx, args.device))


if __name__ == "__main__":
    raise SystemExit(main())
