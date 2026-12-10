"""把曲魂 Metal 近景与未参与制作的原片留验按机位对照。"""

from pathlib import Path
import sys

from PIL import Image, ImageDraw, ImageFont, ImageOps


def review(folder, holdout):
    views = (
        ("Metal · 正侧近景", folder / "hat-oblique.png", (351, 22, 913, 714)),
        ("第 089 集 · 00:03:04.713", holdout / "ep089-000184.713.jpg", (419, 184, 1198, 986)),
        ("Metal · 整身站姿", folder / "whole.png", (480, 16, 809, 708)),
        ("Metal · 侧面近景", folder / "hat-profile.png", (357, 15, 901, 708)),
        ("第 078 集 · 00:12:05.713", holdout / "ep078-000725.713.jpg", (2700, 390, 3440, 1850)),
        ("Metal · 袖手与腰侧垂绳", folder / "waist-sleeves.png", (254, 10, 966, 704)),
    )
    width, height = 485, 470
    board = Image.new("RGB", (3 * width, 2 * height), "#222831")
    draw = ImageDraw.Draw(board)
    font = ImageFont.truetype("/System/Library/Fonts/STHeiti Medium.ttc", 21)
    for index, (label, path, crop) in enumerate(views):
        with Image.open(path) as source:
            image = ImageOps.contain(source.convert("RGB").crop(crop), (465, 422))
        x = index % 3 * width
        y = index // 3 * height
        draw.text((x + 10, y + 9), label, font=font, fill="#f2f3f5")
        board.paste(image, (x + (width - image.width) // 2, y + 39 + (422 - image.height) // 2))
    board.save(folder / "原片留验对照.jpg", quality=94, subsampling=0)


if __name__ == "__main__":
    review(*(Path(arg) for arg in sys.argv[1:]))
