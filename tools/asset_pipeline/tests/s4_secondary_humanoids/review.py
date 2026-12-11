"""用登记过的独立原片和实际 GLB 出图生成外观复审图。"""

from pathlib import Path
import sys

from PIL import Image, ImageDraw, ImageFont, ImageOps


ASSETS = Path("assets")
REFERENCES = {
    "ling-yu-ling": (
        (
            "production/s4_batch2_xinghai/character-boards/ling-yu-ling/holdout/ep120-000989.327.jpg",
            (0.52, .12, .85, .99), "第一二〇集  00:16:29.327  宽袖与肩胸",
            "closeup-front.png", "LOD0 正面近景",
        ),
        (
            "production/s4_batch2_xinghai/character-boards/ling-yu-ling/holdout/ep120-001030.713.jpg",
            (.65, .18, .91, .87), "第一二〇集  00:17:10.713  侧身与后袍",
            "preview/LOD0/LOD0-neutral-side.png", "LOD0 侧身全身",
        ),
    ),
    "le-shang-shi": (
        (
            "catalog/ep001_202/holdout/le-shang-shi-mulan-saint-ep182/ep182-000584.864.jpg",
            (.70, .15, .98, .995), "第一八二集  00:09:44.864  兜帽背面与裙侧",
            "preview/LOD0/LOD0-neutral-side.png", "LOD0 侧身全身",
        ),
        (
            "catalog/ep001_202/holdout/le-shang-shi-mulan-saint-ep182/ep182-000698.254.jpg",
            (.34, .0, .88, .94), "第一八二集  00:11:38.254  眉眼、冠和肩饰",
            "closeup-oblique.png", "LOD0 斜侧近景",
        ),
    ),
}


def review(character, folder):
    board = Image.new("RGB", (1200, 1140), "#e7e9e8")
    draw = ImageDraw.Draw(board)
    font = ImageFont.truetype("/System/Library/Fonts/STHeiti Medium.ttc", 24)
    for row, reference in enumerate(REFERENCES[character]):
        path, crop, title, model, model_title = reference
        original = Image.open(ASSETS / path).convert("RGB")
        region = tuple(round(value * original.size[index % 2]) for index, value in enumerate(crop))
        for column, item in enumerate(((original.crop(region), title), (Image.open(folder / model), model_title))):
            picture, label = item
            x, y = 10 + 600 * column, 10 + 570 * row
            thumb = ImageOps.contain(picture, (580, 514), Image.Resampling.LANCZOS)
            board.paste(thumb, (x + (580 - thumb.width) // 2, y + 8 + (514 - thumb.height) // 2))
            draw.text((x + 12, y + 532), label, fill="#1d2631", font=font)
    board.save(folder / "原片留验对照.jpg", quality=94, subsampling=0)


def compare_motion(folder, result):
    board = Image.new("RGB", (1200, 1390), "#e7e9e8")
    draw = ImageDraw.Draw(board)
    font = ImageFont.truetype("/System/Library/Fonts/STHeiti Medium.ttc", 20)
    for row, (angle, frame) in enumerate((("front", 310), ("rear", 310), ("front", 359), ("rear", 359))):
        for column, (run, label) in enumerate((("metal", "首轮"), (result, "收袍与分件地面接触"))):
            path = folder / f"{run}-{angle}" / "frames" / f"{frame:04d}.jpg"
            original = Image.open(path)
            cropped = original.crop((390, 205, 925, 620)).resize((425, 329), Image.Resampling.LANCZOS)
            x, y = 74 + 600 * column, 347 * row
            board.paste(cropped, (x, y))
            camera = "前斜" if angle == "front" else "后斜"
            draw.text((x, y + 329), f"{label}  {camera}  第 {frame} 帧", fill="#1d2631", font=font)
    board.save(folder / "倒地双机位同帧对照.jpg", quality=94, subsampling=0)


def compare_boots(folder, first, result):
    board = Image.new("RGB", (1080, 1100), "#e7e9e8")
    draw = ImageDraw.Draw(board)
    font = ImageFont.truetype("/System/Library/Fonts/STHeiti Medium.ttc", 20)
    for row, (angle, frame) in enumerate((("front", 84), ("rear", 84), ("front", 109), ("rear", 109))):
        for column, (run, label) in enumerate(((first, "仅收束屈膝"), (result, "追加裙内净空"))):
            path = folder / f"{run}-{angle}" / "frames" / f"{frame:04d}.jpg"
            original = Image.open(path)
            crop = original.crop((465, 188, 857, 537)).resize((285, 254), Image.Resampling.LANCZOS)
            x, y = 111 + 540 * column, 275 * row
            board.paste(crop, (x, y))
            camera = "前斜" if angle == "front" else "后斜"
            draw.text((x, y + 254), f"{label}  {camera}  第 {frame} 帧", fill="#1d2631", font=font)
    board.save(folder / "裤靴净空双机位对照.jpg", quality=94, subsampling=0)


if __name__ == "__main__":
    if sys.argv[1] == "--motion":
        compare_motion(Path(sys.argv[2]), sys.argv[3])
    elif sys.argv[1] == "--boots":
        compare_boots(Path(sys.argv[2]), sys.argv[3], sys.argv[4])
    else:
        review(sys.argv[1], Path(sys.argv[2]))
