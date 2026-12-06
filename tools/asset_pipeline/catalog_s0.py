"""抽取原片参考帧、查询与验证 S0 前 17 集白名单。"""

import argparse
import hashlib
import json
import math
import re
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CATALOG = Path("assets/catalog/s0_pilot/whitelist_ep001_017.json")
EPISODES = set(range(1, 18))
LABELS = {"原片实证", "小说补全", "自由视角补全"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def timestamp(seconds):
    whole, fraction = divmod(round(seconds * 1000), 1000)
    hours, remaining = divmod(whole, 3600)
    minutes, rest = divmod(remaining, 60)
    return f"{hours:02}:{minutes:02}:{rest:02}.{fraction:03}"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def extract_frame(video, seconds):
    require(math.isfinite(seconds) and seconds >= 0, "抽帧时间须为非负有限秒数")
    image = subprocess.check_output(
        [
            "ffmpeg", "-v", "error", "-ss", f"{seconds:.3f}", "-i", str(video),
            "-map", "0:v:0", "-frames:v", "1", "-c:v", "mjpeg", "-q:v", "2",
            "-threads", "1", "-f", "image2pipe", "-",
        ],
        stderr=subprocess.PIPE,
    )
    require(bool(image), f"{video.name} 的 {timestamp(seconds)} 没有可解码画面")
    return image


def check_frame(video, seconds, stored_path, expected_digest, reextract):
    require(sha256(stored_path.read_bytes()) == expected_digest, f"{stored_path} 的留存校验值不符")
    if reextract:
        require(
            sha256(extract_frame(video, seconds)) == expected_digest,
            f"{video.name} {timestamp(seconds)} 按时间码重新抽帧与留存图不同",
        )


def local_file(root, value, directory):
    path = (root / value).resolve()
    expected = (root / directory).resolve()
    require(path.is_relative_to(expected) and path.is_file(), f"文件缺失或目录不符 {value}")
    return path


def frame_moments(index):
    return {round(frame["seconds"] * 1000) for frame in index["frames"]}


def add_focused_moments(pilot, reviewed):
    for pattern in ("focused/*.json", "mo-jiao/*contact.json"):
        for path in pilot.glob(pattern):
            index = read_json(path)
            reviewed[index["episode"]].update(frame_moments(index))
    return reviewed


def check_holdout_moment(key, seconds, reviewed):
    require(round(seconds * 1000) not in reviewed, f"{key} 的盲测时间点已进入非留验联系表")


def validate_catalog(catalog, root, reextract):
    pilot = Path("assets/catalog/s0_pilot")
    episodes = catalog["episodes"]
    records = catalog["assets"]
    episode_numbers = {item["episode"] for item in episodes}
    require(episode_numbers == EPISODES and len(episodes) == 17, "集数须覆盖 001～017 集，每集一项")
    require(len(records) >= 20, "可抽查的白名单条目少于 20 条")
    require({item["episode"] for item in records} == EPISODES, "至少有一集没有白名单条目")
    require(len({item["asset_id"] for item in records}) == len(records), "条目编号重复")
    video_paths = {}
    reviewed = {}
    model_results = {"正常结束": 0, "提前截断": 0}
    for episode in episodes:
        number = episode["episode"]
        video = local_file(root, episode["source_video"], "assets/fanren-episodes-4k")
        require(video.name.startswith(f"{number:03} "), f"第 {number:03} 集原片文件名不符")
        scout = local_file(root, episode["scout_index"], pilot / "episodes" / f"{number:03}")
        index = read_json(scout)
        require(index["episode"] == number and index["video"] == video.name, f"第 {number:03} 集联系表来源不符")
        require(len(index["frames"]) == 24, f"第 {number:03} 集联系表格数不符")
        reviewed[number] = frame_moments(index)
        local_file(root, episode["scout_image"], pilot / "episodes" / f"{number:03}")
        transcript = local_file(root, episode["transcript"], pilot / "transcripts-work")
        require(transcript.name == f"ep{number:03}.json" and read_json(transcript)["segments"], f"第 {number:03} 集台词未就绪")
        model_review = local_file(root, episode["qwen_review"], pilot / "episodes" / f"{number:03}")
        proposal = read_json(model_review)
        require(proposal["episode"] == number and proposal["result"].strip(), f"第 {number:03} 集缺少 Qwen 候选")
        require(
            proposal["finish_reason"] in {"stop", "length"}
            and episode["qwen_finish_reason"] == proposal["finish_reason"],
            f"第 {number:03} 集模型结束状态不符",
        )
        model_results["正常结束" if proposal["finish_reason"] == "stop" else "提前截断"] += 1
        video_paths[number] = video
    add_focused_moments(root / pilot, reviewed)
    frame_counts = validate_records(records, root, pilot, video_paths, reviewed, reextract)
    return {"覆盖集数": len(episodes), "条目": len(records), "模型粗查": model_results, "帧数": frame_counts, "重抽原片": reextract}


def validate_records(records, root, base, video_paths, reviewed, reextract):
    frame_counts = {"原片实证": 0, "盲测": 0}
    reference_digests = set()
    holdout_digests = set()
    for item in records:
        key = item["asset_id"]
        layers = item["evidence_layers"]
        require(set(layers) == LABELS, f"{key} 须具备三层来源")
        require(item["tier"] in {"S", "A", "B", "C"}, f"{key} 资产分级有误")
        require(all(layer["notes"].strip() for layer in layers.values()), f"{key} 缺少来源说明")
        novel = layers["小说补全"]
        require(novel["status"] in {"used", "unused"}, f"{key} 小说状态有误")
        if novel["status"] == "used":
            source = local_file(root, novel["source"], "assets/novel")
            require(novel["chapter"].strip(), f"{key} 缺少小说章节")
            require(novel["anchor"] in source.read_text(encoding="utf-8-sig"), f"{key} 找不到小说定位文本")
        require(item["review"]["observed"].strip(), f"{key} 缺少人工回看记录")
        require(item["review"]["limits"].strip(), f"{key} 缺少可见性说明")
        reference = layers["原片实证"]["frames"]
        holdout = item["holdout"]["frames"]
        require(reference and 1 <= len(holdout) <= 2, f"{key} 缺少原片或独立盲测帧")
        require(item["holdout"]["use"] == "仅验模", f"{key} 盲测用途设置不符")
        video = video_paths[item["episode"]]
        require((root / item["source_video"]).resolve() == video, f"{key} 原片链接不符")
        frame_seconds = set()
        for label, frames, directory, digests in (
            ("原片实证", reference, base / "references" / key, reference_digests),
            ("盲测", holdout, base / "holdout" / key, holdout_digests),
        ):
            for frame in frames:
                seconds = frame["seconds"]
                require(math.isfinite(seconds) and seconds >= 0 and frame["timecode"] == timestamp(seconds), f"{key} 时间码有误")
                milliseconds = round(seconds * 1000)
                require(milliseconds not in frame_seconds, f"{key} 在同一时间重复选帧")
                if label == "盲测":
                    check_holdout_moment(key, seconds, reviewed[item["episode"]])
                frame_seconds.add(milliseconds)
                require(frame["notes"].strip(), f"{key} 缺少帧说明")
                path = local_file(root, frame["file"], directory)
                digest = frame["sha256"]
                require(re.fullmatch(r"[0-9a-f]{64}", digest), f"{key} 留存校验值格式有误")
                check_frame(video, seconds, path, digest, reextract)
                digests.add(digest)
                frame_counts[label] += 1
    require(not reference_digests & holdout_digests, "原片参考与盲测帧有相同画面文件")
    return frame_counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    extract = subcommands.add_parser("extract", help="抽取原始画面，不添加水印")
    verify_frame = subcommands.add_parser("verify-frame", help="重新抽取单帧并核验来源与留存")
    for command in (extract, verify_frame):
        command.add_argument("video", type=Path)
        command.add_argument("seconds", type=float)
        command.add_argument("output", type=Path)
    verify_frame.add_argument("sha256")
    verify = subcommands.add_parser("verify", help="验证白名单、帧文件及可选的原片重抽")
    query = subcommands.add_parser("query", help="按集数或编号查询白名单")
    for command in (verify, query):
        command.add_argument("--root", type=Path, default=ROOT)
        command.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG)
    verify.add_argument("--reextract", action="store_true", help="重新抽取全部原片帧并核对")
    query.add_argument("--episode", type=int, choices=sorted(EPISODES))
    query.add_argument("--id")
    args = parser.parse_args()

    try:
        if args.command == "extract":
            require(args.output.resolve() != args.video.resolve(), "抽帧输出不能覆盖原片")
            frame = extract_frame(args.video, args.seconds)
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_bytes(frame)
            print(sha256(frame))
        elif args.command == "verify-frame":
            check_frame(args.video, args.seconds, args.output, args.sha256, True)
            print(f"{timestamp(args.seconds)} 通过")
        else:
            catalog = read_json(args.root / args.catalog)
            if args.command == "verify":
                result = validate_catalog(catalog, args.root, args.reextract)
            else:
                result = [
                    item for item in catalog["assets"]
                    if (args.episode is None or item["episode"] == args.episode)
                    and (args.id is None or item["asset_id"] == args.id)
                ]
            print(json.dumps(result, ensure_ascii=False, indent=2))
    except subprocess.CalledProcessError as error:
        parser.error(error.stderr.decode(errors="replace").strip() or str(error))
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
