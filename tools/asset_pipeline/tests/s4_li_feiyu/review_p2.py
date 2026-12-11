"""制作厉飞雨 P2 彩版与第 002、006 集独立留验对照。"""

import argparse
import hashlib
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parents[4]
ACTOR = ROOT / "assets/production/s4_batch1_tiannan/character-boards/li-feiyu"
FONT = "/System/Library/Fonts/STHeiti Medium.ttc"


def tile(sheet, draw, path, origin, label, font, crop=None):
    x, y = origin
    with Image.open(path) as image:
        shown = image.crop(crop) if crop else image.copy()
    shown.thumbnail((390, 420), Image.Resampling.LANCZOS)
    sheet.paste(shown.convert("RGB"), (x + (390 - shown.width) // 2, y + (420 - shown.height) // 2))
    draw.text((x, y + 427), label, fill="#edf0f3", font=font)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rig", nargs="?", type=Path, default=ACTOR / "rig-p2-studio-v1")
    args = parser.parse_args()
    evidence = json.loads((ACTOR / "holdout/evidence.json").read_text())
    frames = {frame["episode"]: frame for frame in evidence["frames"]}
    sheet = Image.new("RGB", (1272, 1004), "#242c34")
    draw = ImageDraw.Draw(sheet)
    title = ImageFont.truetype(FONT, 28)
    label = ImageFont.truetype(FONT, 18)
    draw.text((20, 14), "厉飞雨 · P2 彩版与独立留验", fill="#edf0f3", font=title)
    neutral = args.rig / "neutral"
    source = "closed-color" if (neutral / "closed-color-neutral-side.png").exists() else "rigged"
    for row, (episode, views, crop) in enumerate((
        (2, ((neutral / f"{source}-neutral-side.png", "彩版侧身"),
             (neutral / f"{source}-neutral-back.png", "彩版背身")), (1450, 650, 2120, 2140)),
        (6, ((args.rig / "closeup-oblique.png", "彩版前斜近景"),
             (args.rig / "closeup-side.png", "彩版侧脸近景")), (690, 15, 1840, 1580)),
    )):
        y = 51 + 469 * row
        for column, (path, caption) in enumerate(views):
            tile(sheet, draw, path, (20 + 420 * column, y), caption, label)
        frame = frames[episode]
        path = ACTOR / "holdout" / frame["file"]
        if hashlib.sha256(path.read_bytes()).hexdigest() != frame["sha256"]:
            raise ValueError(f"第 {episode:03} 集独立留验帧指纹不符。")
        tile(sheet, draw, path, (860, y), f'第 {episode:03} 集 · {frame["timecode"]}', label, crop)
    sheet.save(args.rig / "P2彩版与独立留验.jpg", quality=94, subsampling=0)


if __name__ == "__main__":
    main()
