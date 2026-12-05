"""从原片指定时间点生成带编号的联系表和格子索引。"""

import argparse
import io
import json
import math
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


COLUMNS = 4
FRAME_WIDTH = 256
FRAME_HEIGHT = 144
LABEL_HEIGHT = 27
MAX_FRAMES = 26


def timecode(seconds: float) -> str:
    whole, fraction = divmod(round(seconds * 1000), 1000)
    hours, remaining = divmod(whole, 3600)
    minutes, whole_seconds = divmod(remaining, 60)
    return f"{hours:02}:{minutes:02}:{whole_seconds:02}.{fraction:03}"


def video_duration(video: Path) -> float:
    probe = subprocess.check_output(
        [
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=duration:format=duration", "-of", "json",
            str(video),
        ],
        stderr=subprocess.PIPE,
    )
    metadata = json.loads(probe)
    if not metadata.get("streams"):
        raise ValueError("找不到视频画面流")
    for record in (metadata["streams"][0], metadata.get("format", {})):
        duration = record.get("duration")
        if duration not in (None, "N/A"):
            value = float(duration)
            if math.isfinite(value) and value > 0:
                return value
    raise ValueError("无法读取视频时长")


def frame_image(video: Path, seconds: float) -> Image.Image:
    encoded = subprocess.check_output(
        [
            "ffmpeg", "-v", "error", "-ss", f"{seconds:.3f}", "-i", str(video),
            "-map", "0:v:0", "-frames:v", "1", "-vf",
            f"scale={FRAME_WIDTH}:{FRAME_HEIGHT}:force_original_aspect_ratio=decrease",
            "-f", "image2pipe", "-c:v", "png", "-threads", "1", "-",
        ],
        stderr=subprocess.PIPE,
    )
    if not encoded:
        raise ValueError(f"{timecode(seconds)} 没有解码出画面")
    with Image.open(io.BytesIO(encoded)) as image:
        return image.convert("RGB")


def build_contact_sheet(video: Path, output: Path, episode: int, moments: list[float]) -> None:
    video = video.resolve(strict=True)
    if output.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
        raise ValueError("联系表输出须为 JPG 或 PNG")
    if output.resolve() == video:
        raise ValueError("联系表路径与原片相同")
    if not 1 <= len(moments) <= MAX_FRAMES:
        raise ValueError(f"每张联系表需要 1 至 {MAX_FRAMES} 个时间点")
    if any(not math.isfinite(moment) or moment < 0 for moment in moments):
        raise ValueError("时间点须为非负有限的秒数")
    moments = [round(moment, 3) for moment in moments]
    if len(set(moments)) != len(moments):
        raise ValueError("时间点重复（精确到毫秒）")
    duration = video_duration(video)
    if any(moment >= duration for moment in moments):
        raise ValueError(f"时间点必须小于视频时长 {duration:.3f} 秒")

    columns = min(COLUMNS, len(moments))
    rows = math.ceil(len(moments) / columns)
    cell_height = FRAME_HEIGHT + LABEL_HEIGHT
    sheet = Image.new("RGB", (columns * FRAME_WIDTH, rows * cell_height), (27, 29, 32))
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(size=14)
    frames = []
    for index, moment in enumerate(moments):
        row, column = divmod(index, columns)
        x, y = column * FRAME_WIDTH, row * cell_height
        with frame_image(video, moment) as frame:
            sheet.paste(frame, (x + (FRAME_WIDTH - frame.width) // 2, y + (FRAME_HEIGHT - frame.height) // 2))
        cell = chr(ord("A") + index)
        stamp = timecode(moment)
        draw.text((x + 7, y + FRAME_HEIGHT + 4), f"{cell}  EP{episode:03}  {stamp}", fill="white", font=font)
        frames.append({"cell": cell, "seconds": moment, "timecode": stamp})

    output.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(output, quality=94)
    index_path = output.with_suffix(".json")
    index_path.write_text(
        json.dumps({"episode": episode, "video": video.name, "frames": frames}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--episode", type=int, required=True)
    parser.add_argument("seconds", nargs="+", type=float)
    args = parser.parse_args()
    if args.episode < 1:
        parser.error("集数须大于零")
    try:
        build_contact_sheet(args.video, args.output, args.episode, args.seconds)
    except subprocess.CalledProcessError as error:
        parser.error(error.stderr.decode(errors="replace").strip() or str(error))
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
