"""对照同一创世条件的多个种子，以及同一种子的东西方位变化。"""

import argparse
import json
from pathlib import Path

import numpy as np

from stage2.layouts import validate_layout
from stage2.simulator import run
from .model import GenesisG


CONDITIONS = {
    "spawn_region": "pine_valley", "stream_direction": "east",
    "rain": {"pine_valley": 0}, "recent_rain": {"pine_valley": True},
}
SIDES = ("west", "east")


def compare(model, seeds):
    attempts = []
    for seed in seeds:
        for side in SIDES:
            conditions = {**CONDITIONS, "ridge_side": side}
            world = model.generate(conditions, seed)
            errors = validate_layout(world, conditions)
            record = {"seed": seed, "conditions": conditions, "errors": errors, "initial": None}
            if not errors:
                result = run(world, [], 24, keep_ticks={24})
                record["reference_steps"] = result["snapshots"][-1]["tick"]
                record["initial"] = world
            attempts.append(record)
    return attempts


def render_png(attempts, output):
    from matplotlib import font_manager
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch

    palette = {"pine_valley": (0.32, 0.52, 0.38), "wetland": (0.40, 0.64, 0.67), "ridge": (0.66, 0.54, 0.40)}
    choices = {}
    for row in attempts:
        if row["initial"] is not None:
            choices.setdefault(row["seed"], {})[row["conditions"]["ridge_side"]] = row["initial"]
    pairs = [(seed, layouts) for seed, layouts in choices.items() if len(layouts) == 2][:3]
    if not pairs:
        raise ValueError("没有两种方位均通过验收的种子，无法绘制地图对照")

    font_file = Path("/System/Library/Fonts/Hiragino Sans GB.ttc")
    chinese = font_file.is_file()
    font = font_manager.FontProperties(fname=font_file) if chinese else font_manager.FontProperties()
    title = "创世模型 G · 同一条件换种子" if chinese else "Genesis G · Different seeds, same conditions"
    subtitle = ("松谷出发 · 雨刚停 · 溪水向东 · 每一行使用同一个种子"
                if chinese else "Pine valley spawn · Rain just stopped · Stream flows east · Same seed per row")
    headings = ("岩脊在溪西", "岩脊在溪东") if chinese else ("Ridge west of stream", "Ridge east of stream")
    seed_label = "种子" if chinese else "Seed"

    figure = Figure(figsize=(8.3, 3.0 + len(pairs) * 3.0), facecolor="#f8f5ef")
    FigureCanvasAgg(figure)
    figure.text(0.5, 0.964, title, ha="center", fontsize=22, color="#26332a", fontproperties=font)
    figure.text(0.5, 0.934, subtitle, ha="center", fontsize=11, color="#526158", fontproperties=font)
    axes = figure.subplots(len(pairs), 2, squeeze=False)
    figure.subplots_adjust(left=0.14, right=0.94, top=0.87, bottom=0.12, wspace=0.12, hspace=0.22)
    for index, (seed, layouts) in enumerate(pairs):
        for column, side in enumerate(SIDES):
            axis = axes[index, column]
            world = layouts[side]
            terrain = world["terrain"]
            colors = np.asarray([[palette[region] for region in row] for row in terrain["region_ids"]])
            heights = np.asarray(terrain["heights"])
            shade = 0.93 + (heights - heights.min()) / max(np.ptp(heights), 1) * 0.28
            colors = np.clip(colors * shade[..., None], 0, 1)
            extent = (-43.5, 43.5, 43.5, -43.5)
            axis.imshow(colors, extent=extent, origin="upper", interpolation="nearest")
            coordinates = np.arange(-42, 43, 3)
            axis.contour(coordinates, coordinates, heights, levels=7, linewidths=0.38, colors="#232b23", alpha=0.45)
            stream = np.asarray(terrain["stream"])
            axis.plot(stream[:, 0], stream[:, 2], "#bce8ff", linewidth=2.0)
            x, _, z = world["entities"]["han-li"]["position"]
            axis.scatter(x, z, s=36, facecolor="#fff8cb", edgecolor="#292f25", zorder=6, linewidth=0.9)
            x, _, z = world["regions"]["ridge"]["center"]
            axis.scatter(x, z, s=32, marker="^", facecolor="#fcbd73", edgecolor="#292f25", zorder=6, linewidth=0.9)
            axis.set(xlim=(-43.5, 43.5), ylim=(43.5, -43.5), xticks=[], yticks=[])
            for spine in axis.spines.values():
                spine.set_color("#546252")
                spine.set_linewidth(0.5)
            if index == 0:
                axis.set_title(headings[column], pad=12, fontsize=13, fontproperties=font)
            if column == 0:
                axis.set_ylabel(f"{seed_label} {seed}", rotation=0, labelpad=33, fontsize=10, fontproperties=font)
    names = ("松谷", "溪潭湿地", "裸岩山脊", "溪流", "出生点", "山脊高点") if chinese else (
        "Pine valley", "Wetland", "Ridge", "Stream", "Spawn", "Ridge peak")
    symbols = [*(Patch(facecolor=palette[key], label=name) for key, name in zip(palette, names[:3])),
               Line2D([0], [0], color="#759fba", label=names[3]),
               Line2D([0], [0], marker="o", color="none", markeredgecolor="#292f25", markerfacecolor="#fff8cb", label=names[4]),
               Line2D([0], [0], marker="^", color="none", markeredgecolor="#292f25", markerfacecolor="#fcbd73", label=names[5])]
    figure.legend(handles=symbols, ncols=3, loc="lower center", bbox_to_anchor=(0.53, 0.045), frameon=False, prop=font)
    figure.savefig(output, dpi=148, facecolor=figure.get_facecolor())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("weights", type=Path)
    parser.add_argument("output", type=Path, help="候选初态与拒收原因的输出 JSON")
    parser.add_argument("--seeds", type=int, nargs="+", default=list(range(41, 47)))
    parser.add_argument("--png", type=Path, help="绘制合规的东西方位对照，需要 Matplotlib")
    args = parser.parse_args()
    attempts = compare(GenesisG.load(args.weights), args.seeds)
    with args.output.open("w", encoding="utf-8") as destination:
        json.dump({"attempts": attempts}, destination, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        destination.write("\n")
    if args.png:
        render_png(attempts, args.png)
    print(f"{sum(not row['errors'] for row in attempts)}/{len(attempts)} 个候选通过初态检查")


if __name__ == "__main__":
    main()
