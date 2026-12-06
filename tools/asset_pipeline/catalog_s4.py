"""盘点原片、分批准备核片资料与查看 S4 进度。"""

import argparse
import fcntl
import json
import math
import re
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

from .catalog_s0 import ROOT, read_json, require


EPISODES = range(1, 203)
SOURCES = Path("assets/fanren-episodes-4k")
CATALOG = Path("assets/catalog/ep001_202")
DEFAULT_MODEL = "mlx-community/whisper-small-mlx"


def batch(episode):
    require(episode in EPISODES, "集数须在 001～202")
    return 1 + (episode > 60) + (episode > 152)


def inventory(directory):
    require(directory.is_dir(), f"原片目录不存在 {directory}")
    found = {}
    for source in sorted(directory.iterdir()):
        match = re.match(r"([0-9]{3}) ", source.name)
        if not match or source.suffix.lower() != ".mp4" or not source.is_file():
            continue
        number = int(match[1])
        batch(number)
        require(number not in found, f"第 {number:03} 集存在多份原片")
        found[number] = source
    return found


def source_identity(video):
    info = video.stat()
    return {"name": video.name, "bytes": info.st_size, "mtime_ns": info.st_mtime_ns}


def write_json(path, data):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as output:
        pending = Path(output.name)
        try:
            json.dump(data, output, ensure_ascii=False, indent=2, allow_nan=False)
            output.write("\n")
            output.close()
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)


def valid_segment(segment):
    start, end, line = segment["start"], segment["end"], segment["text"]
    return math.isfinite(start) and math.isfinite(end) and 0 <= start < end and bool(line.strip())


def current_transcript(path, episode, source, model=None):
    try:
        data = read_json(path)
        if (data["episode"] == episode and data["source"] == source
                and (model is None or data["model"] == model)
                and data["segments"] and all(valid_segment(segment) for segment in data["segments"])):
            return data
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return None


def audio_ready(path):
    try:
        with wave.open(str(path), "rb") as sound:
            sound.setpos(sound.getnframes() - 1)
            return len(sound.readframes(1)) == 2
    except (OSError, EOFError, wave.Error):
        return False


def transcribe_episode(root, episode, video, model, transcribe):
    target = root / "episodes" / f"{episode:03}"
    target.mkdir(parents=True, exist_ok=True)
    with (target / ".transcribe.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        source = source_identity(video)
        path = target / "transcript.json"
        transcript = current_transcript(path, episode, source, model)
        if transcript and audio_ready(target / "audio.wav"):
            return False
        with tempfile.TemporaryDirectory(dir=target) as temporary:
            audio = Path(temporary) / "audio.wav"
            subprocess.run([
                "ffmpeg", "-nostdin", "-v", "error", "-i", str(video), "-map", "0:a:0",
                "-af", "aresample=async=1:first_pts=0", "-ac", "1", "-ar", "16000",
                "-c:a", "pcm_s16le", str(audio),
            ], check=True, stderr=subprocess.PIPE)
            if transcript is None:
                result = transcribe(audio, model)
                segments = [
                    {key: segment[key] for key in ("start", "end", "text")}
                    for segment in result["segments"] if valid_segment(segment)
                ]
                require(segments, f"第 {episode:03} 集没有有效台词段")
                transcript = {"episode": episode, "source": source, "model": model, "segments": segments}
            require(source == source_identity(video), f"第 {episode:03} 集原片在转写期间发生变化")
            audio.replace(target / "audio.wav")
            write_json(path, transcript)
        return True


def recognize(audio, model):
    import mlx_whisper

    return mlx_whisper.transcribe(str(audio), path_or_hf_repo=model, language="zh", verbose=None)


def status(root):
    from .catalog_s4_review import QWEN, legacy_scout, prepared_sheets, review_index

    sources = inventory(root / SOURCES)
    curated = set()
    for catalog in (
        root / "assets/catalog/s0_pilot/whitelist_ep001_017.json", root / CATALOG / "whitelist_reviewed.json",
    ):
        if catalog.exists():
            curated.update(row["episode"] for row in read_json(catalog)["assets"])
    episodes = []
    for number in EPISODES:
        video = sources.get(number)
        record = {
            "episode": number, "batch": batch(number), "source": video.name if video else None,
            "transcribed": False, "scout_ready": False, "qwen_status": "待粗查",
            "has_whitelist_entry": number in curated and video is not None,
        }
        if video and number <= 17:
            pilot = root / "assets/catalog/s0_pilot"
            transcript = pilot / "transcripts-work" / f"ep{number:03}.json"
            folder = pilot / "episodes" / f"{number:03}"
            record["transcribed"] = transcript.is_file() and bool(read_json(transcript).get("segments"))
            record["scout_ready"] = (folder / "scout.jpg").is_file() and (folder / "scout.json").is_file()
            review = folder / "qwen_scout.json"
            if review.is_file():
                record["qwen_status"] = {"stop": "待回看", "length": "截断"}.get(
                    read_json(review).get("finish_reason"), "待粗查",
                )
            recovery = root / CATALOG / "episodes" / f"{number:03}"
            source = source_identity(video)
            index = review_index(recovery, source)
            if record["scout_ready"] and index:
                try:
                    legacy = legacy_scout(folder, video, number)
                    for name in ("qwen_scout.json", "qwen_error.json"):
                        recovered = recovery / name
                        if not recovered.is_file():
                            continue
                        data = read_json(recovered)
                        if (data.get("source") == source and data.get("model") == QWEN
                                and data.get("image_sha256") == index["image_sha256"]
                                and data.get("index_sha256") == legacy["index_sha256"]):
                            record["qwen_status"] = data.get("status", "待回看")
                            break
                except (OSError, ValueError, KeyError, TypeError):
                    record["qwen_status"] = "粗查失败"
        elif video:
            source = source_identity(video)
            target = root / CATALOG / "episodes" / f"{number:03}"
            record["transcribed"] = bool(current_transcript(target / "transcript.json", number, source))
            sheets = prepared_sheets(target, source)
            record["scout_ready"] = bool(sheets)
            signatures = {stem: sheet["image_sha256"] for stem, sheet in sheets.items()}
            for name, model_status in (("qwen_scout.json", "待回看"), ("qwen_error.json", "粗查失败")):
                review = target / name
                if signatures and review.is_file():
                    data = read_json(review)
                    if (data.get("source") == source and data.get("model") == QWEN
                            and data.get("sheets", {"scout": data.get("image_sha256")}) == signatures):
                        record["qwen_status"] = data.get("status", model_status)
                        break
        episodes.append(record)
    return episodes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    subcommands = parser.add_subparsers(dest="command", required=True)
    subcommands.add_parser("status", help="列出全部集数的原片和转写状态")
    transcribe = subcommands.add_parser("transcribe", help="续跑指定集数的本机转写")
    transcribe.add_argument("first", type=int, choices=range(18, 203), metavar="起始集")
    transcribe.add_argument("last", type=int, choices=range(18, 203), metavar="结束集")
    transcribe.add_argument("--model", default=DEFAULT_MODEL)
    args = parser.parse_args()
    try:
        if args.command == "status":
            print(json.dumps(status(args.root), ensure_ascii=False, indent=2))
            return 0
        require(args.first <= args.last, "起始集不得大于结束集")
        sources = inventory(args.root / SOURCES)
        numbers = range(args.first, args.last + 1)
        failures = 0
        for number in numbers:
            try:
                require(number in sources, f"缺少原片，第 {number:03} 集待补")
                wrote = transcribe_episode(args.root / CATALOG, number, sources[number], args.model, recognize)
                result = "完成转写" if wrote else "复用已有转写"
                print(f"{number:03} {result}", flush=True)
            except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.CalledProcessError) as error:
                failures += 1
                detail = error.stderr.decode(errors="replace").strip() if isinstance(error, subprocess.CalledProcessError) else str(error)
                print(f"{number:03} 转写失败 {detail}", file=sys.stderr, flush=True)
        return int(bool(failures))
    except (OSError, ValueError, ImportError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    sys.exit(main())
