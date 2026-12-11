"""对照南宫婉两版同机位近景和未用于制作的原片留验。"""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parents[4]
CHARACTER = ROOT / "assets/production/s4_batch3_mulan/character-boards/nan-gong-wan"
CANDIDATE = CHARACTER / "rig-local-v4"
WHITELIST = ROOT / "assets/catalog/ep001_202/whitelist_reviewed.json"
FONT = "/System/Library/Fonts/STHeiti Medium.ttc"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def load_image(path, box=None):
    with Image.open(path) as source:
        return (source.crop(box) if box else source).convert("RGB")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    versions_to_review = parser.add_mutually_exclusive_group()
    versions_to_review.add_argument("--studio-p2", action="store_true")
    versions_to_review.add_argument("--studio-p2-detail", action="store_true")
    args = parser.parse_args()
    approved = next(asset for asset in json.loads(WHITELIST.read_text())["assets"]
                    if asset["asset_id"] == "nangong-wan-ep183")
    frames = approved["holdout"]["frames"]
    boxes = json.loads((CHARACTER / "texture/local-pbr-v2/holdout-review-crops.json").read_text())
    sources = {digest(path) for path in (CHARACTER / "source").glob("*.jpg")}
    sheet = Image.new("RGB", (1672, 1106), "#1e262d")
    draw = ImageDraw.Draw(sheet)
    title = "南宫婉 · 眼睑、鼻翼与镂空银饰复验"
    images = [(CANDIDATE, "before", "旧版"), (CANDIDATE, "after", "修整与绑定版")]
    output = CANDIDATE / "眼鼻银饰同机位与独立留验.jpg"
    if args.studio_p2 or args.studio_p2_detail:
        baseline = CHARACTER / "rig-p2-studio-v1"
        title = "南宫婉 · P2.0 4K 彩版同机位与原片留验"
        images = [(baseline, "hd-reference", "H3.5 修整版"), (baseline, "p2", "P2.0 4K PBR")]
        output = baseline / "P2彩版同机位与独立留验.jpg"
    if args.studio_p2_detail:
        detail = CHARACTER / "rig-p2-studio-v3"
        title = "南宫婉 · P2.0 鼻唇和簪花同机位复验"
        images = [(baseline, "p2", "Studio PBR 修闭版"), (detail, "detail", "鼻唇与簪花复修版")]
        output = detail / "P2近景修整与独立留验.jpg"
    draw.text((22, 15), title, "#f3f4f6", font=ImageFont.truetype(FONT, 31))
    labels = ImageFont.truetype(FONT, 19)
    for row, angle in enumerate(("oblique", "side")):
        y = 64 + row * 519
        for column, (folder, version, heading) in enumerate(images):
            x = 22 + column * 516
            rendered = load_image(folder / f"{version}-{angle}.png")
            rendered.thumbnail((500, 480), Image.Resampling.LANCZOS)
            sheet.paste(rendered, (x + (500 - rendered.width) // 2, y))
            description = f'{"前斜" if row == 0 else "侧视"} · {heading}'
            draw.text((x, y + 484), description, "#f3f4f6", font=labels)
        frame = frames[row]
        path = ROOT / frame["file"]
        if digest(path) != frame["sha256"] or frame["sha256"] in sources:
            raise ValueError("南宫婉独立留验帧缺失或与制作素材重复。")
        holdout = load_image(path, tuple(boxes[row]))
        holdout.thumbnail((598, 480), Image.Resampling.LANCZOS)
        sheet.paste(holdout, (1054 + (598 - holdout.width) // 2, y + (480 - holdout.height) // 2))
        draw.text((1054, y + 484), f'第 183 集独立留验 · {frame["timecode"]}', "#f3f4f6", font=labels)
    sheet.save(output, quality=94, subsampling=0)


if __name__ == "__main__":
    main()
