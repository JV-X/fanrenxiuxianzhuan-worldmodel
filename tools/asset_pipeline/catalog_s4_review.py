"""为 S4 准备台词候选与联系表，并用本机 Qwen 粗查画面。"""

import argparse
import base64
import json
import re
import subprocess
import sys
import tempfile
import urllib.request
from collections import Counter
from itertools import zip_longest
from pathlib import Path

from .catalog_s0 import ROOT, read_json, require, sha256
from .catalog_s4 import CATALOG, SOURCES, current_transcript, inventory, source_identity, write_json


TERMS = {
    "燕家堡": ("燕家堡", "燕家保", "燕家宝", "燕翎堡", "燕翎保"),
    "鬼灵门": ("鬼灵门", "鬼灵们"),
    "韩立": ("韩立", "韩厉", "韩力"),
    "燕如嫣": ("燕如嫣", "燕如烟"),
    "王蝉": ("王蝉", "王禅"),
    "董萱儿": ("董萱儿", "董宣儿"),
    "南宫婉": ("南宫婉", "南宫晚"),
    "黄枫谷": ("黄枫谷", "黄峰谷"),
    "神手谷": ("神手谷",), "太南谷": ("太南谷", "太南小会"),
    "血色禁地": ("血色禁地", "血色静地", "血色试炼"),
    "古传送阵": ("古传送阵", "古传送镇"), "掌天瓶": ("掌天瓶", "小绿瓶"),
    "金蚨子母刃": ("金蚨子母刃", "金符子母刃"),
    "魁星岛": ("魁星岛", "奎星岛"), "天星城": ("天星城", "天星成"),
    "虚天殿": ("虚天殿", "虚天店"), "冰火道": ("冰火道", "冰火岛"),
    "虚天鼎": ("虚天鼎", "虚天顶"), "乾蓝冰焰": ("乾蓝冰焰", "乾蓝冰炎"),
    "血玉蜘蛛": ("血玉蜘蛛", "血域蜘蛛"), "噬金虫": ("噬金虫", "食金虫"), "啼魂": ("啼魂", "提魂"),
    "外星海": ("外星海",), "奇渊岛": ("奇渊岛", "奇缘岛"), "裂风兽": ("裂风兽", "烈风兽"),
    "风雷翅": ("风雷翅", "风雷赤"), "阴冥": ("阴冥", "阴明"), "鬼雾": ("鬼雾", "鬼物"),
    "落云宗": ("落云宗", "洛云宗"), "结婴": ("结婴", "结英"),
    "青竹蜂云剑": ("青竹蜂云剑", "青竹风云剑"), "辟邪神雷": ("辟邪神雷", "避邪神雷"),
    "大庚剑阵": ("大庚剑阵", "大耕剑阵"), "慕兰": ("慕兰", "木兰"),
    "天澜圣兽": ("天澜圣兽", "天蓝圣兽"), "银月": ("银月", "银悦"),
}
ALIASES = {alias: term for term, variants in TERMS.items() for alias in variants}
TERM_PATTERN = re.compile("|".join(sorted(map(re.escape, ALIASES), key=len, reverse=True)))
QWEN = "qwen4-35b-a3b"
QWEN_URL = "http://127.0.0.1:8088/v1/chat/completions"
CATEGORIES = {"地点", "角色", "妖兽", "器物", "事件"}
PILOT = Path("assets/catalog/s0_pilot")
NO_CANDIDATES = "无可用镜头"


class ReviewTruncated(ValueError):
    pass


class ReviewFormatError(ValueError):
    pass


def novel_index(directory):
    require(directory.is_dir(), f"小说目录不存在 {directory}")
    matches = {term: [] for term in TERMS}
    for path in sorted(directory.glob("第*.txt")):
        chapter = path.read_text(encoding="utf-8-sig")
        counts = Counter(ALIASES[match] for match in TERM_PATTERN.findall(chapter))
        title = path.stem.partition("-")[2]
        for term, count in counts.items():
            prefix = max((len(term[:size]) for size in range(2, len(term) + 1) if term[:size] in title), default=0)
            matches[term].append((-prefix, -count, path.name))
    return {
        term: [name for _, _, name in sorted(entries)[:3]]
        for term, entries in matches.items()
    }


def find_candidates(segments, chapters):
    candidates = []
    for segment in segments:
        for matched in dict.fromkeys(TERM_PATTERN.findall(segment["text"])):
            term = ALIASES[matched]
            candidates.append({
                "term": term, "matched": matched, "start": segment["start"],
                "end": segment["end"], "novel_candidates": chapters.get(term, []),
            })
    return candidates


def candidate_moments(candidates, duration):
    by_term = {}
    for hit in candidates:
        time = round((hit["start"] + hit["end"]) / 2, 3)
        selected = by_term.setdefault(hit["term"], [])
        if 0 <= time < duration and (not selected or time - selected[-1] >= 25):
            selected.append(time)
    # 先覆盖不同名词，再为同一个名词补看其他时段。
    ordered = [time for group in zip_longest(*by_term.values()) for time in group if time is not None]
    return sorted(list(dict.fromkeys(ordered))[:24])


def review_index(target, source, stem="scout"):
    try:
        data = read_json(target / f"{stem}.json")
        if data["source"] == source and data["image_sha256"] == sha256((target / f"{stem}.jpg").read_bytes()):
            return data
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def prepare_sheet(target, number, video, source, stem, moments):
    from .contact_sheet import build_contact_sheet

    index = review_index(target, source, stem)
    if index is None or [row["seconds"] for row in index["frames"]] != [round(time, 3) for time in moments]:
        with tempfile.TemporaryDirectory(dir=target) as temporary:
            image = Path(temporary) / f"{stem}.jpg"
            build_contact_sheet(video, image, number, moments)
            index = read_json(image.with_suffix(".json"))
            index["source"] = source
            index["image_sha256"] = sha256(image.read_bytes())
            require(source == source_identity(video), f"第 {number:03} 集原片在制图期间发生变化")
            image.replace(target / image.name)
            write_json(target / f"{stem}.json", index)


def prepare_episode(target, number, video, chapters):
    from .contact_sheet import video_duration

    source = source_identity(video)
    transcript = current_transcript(target / "transcript.json", number, source)
    require(transcript, f"第 {number:03} 集缺少有效转写")
    candidates = find_candidates(transcript["segments"], chapters)
    duration = video_duration(video)
    prepare_sheet(target, number, video, source, "scout", [duration * (index + 1) / 25 for index in range(24)])
    moments = candidate_moments(candidates, duration)
    if moments:
        # 用时间点生成名称，补拍时保留过往联系表和盲测排除记录。
        key = sha256(json.dumps(moments).encode())[:12]
        prepare_sheet(target, number, video, source, f"focus-candidates-{key}", moments)
    write_json(target / "candidates.json", {"episode": number, "source": source, "candidates": candidates})


def parse_review(choice, frames, *, allow_empty=False):
    if choice["finish_reason"] == "length":
        raise ReviewTruncated("Qwen 回复截断")
    require(choice["finish_reason"] == "stop", "Qwen 回复未正常结束")
    content = (choice["message"]["content"] or "").strip()
    if allow_empty and content.strip("。.!！ *`") == NO_CANDIDATES:
        return []
    slots = {frame["cell"]: frame["seconds"] for frame in frames}
    rows = []
    for line in content.splitlines():
        cleaned = line.strip().removeprefix("- ").replace("｜", "|").strip("|")
        fields = [field.strip().strip("*`").strip() for field in cleaned.split("|", 2)]
        if len(slots) == 1 and len(fields) == 2 and fields[0] in CATEGORIES:
            fields.insert(0, next(iter(slots)))
        if len(fields) == 3 and fields[0] in slots and fields[1] in CATEGORIES and fields[2]:
            cell, category, observed = fields
            rows.append({"cell": cell, "seconds": slots[cell], "category": category, "observed": observed})
    if not rows:
        raise ReviewFormatError("Qwen 未返回可定位候选")
    return rows


def review_split_sheet(image, frames, recognize, *, rows_per_part=2):
    from PIL import Image
    from .contact_sheet import COLUMNS, FRAME_HEIGHT, FRAME_WIDTH, LABEL_HEIGHT

    height = FRAME_HEIGHT + LABEL_HEIGHT
    chunk_size = COLUMNS * rows_per_part
    result = []
    with Image.open(image) as original, tempfile.TemporaryDirectory() as folder:
        for start in range(0, len(frames), chunk_size):
            top = (start // COLUMNS) * height
            part = Path(folder) / f"part-{start}.jpg"
            subset = frames[start:start + chunk_size]
            bottom = top + ((len(subset) + COLUMNS - 1) // COLUMNS) * height
            require(bottom <= original.height, "联系表图像高度与格子索引不符")
            with original.crop((0, top, original.width, bottom)) as strip:
                strip.save(part, quality=94)
            try:
                result.extend(recognize(part, subset))
            except (ReviewTruncated, ReviewFormatError):
                if rows_per_part > 1:
                    result.extend(review_split_sheet(part, subset, recognize, rows_per_part=1))
                else:
                    for index, frame in enumerate(subset):
                        left = index * FRAME_WIDTH
                        cell = Path(folder) / f"part-{start}-cell-{index}.jpg"
                        with original.crop((left, top, left + FRAME_WIDTH, bottom)) as single:
                            single.save(cell, quality=94)
                        result.extend(recognize(cell, [frame]))
    return result


def legacy_scout(folder, video, number):
    index = read_json(folder / "scout.json")
    require(index["episode"] == number and index["video"] == video.name, f"第 {number:03} 集 S0 联系表来源不符")
    image = (folder / "scout.jpg").read_bytes()
    return {**index, "image_sha256": sha256(image),
            "index_sha256": sha256(json.dumps(index["frames"], sort_keys=True).encode())}


def prepared_sheets(target, source):
    index = review_index(target, source)
    if not index:
        return {}
    sheets = {"scout": index}
    for sheet in sorted(target.glob("focus-candidates-*.jpg")):
        focus = review_index(target, source, sheet.stem)
        if focus:
            sheets[sheet.stem] = focus
    return sheets


def review_episode(target, number, video, *, pilot_folder=None):
    source = source_identity(video)
    if pilot_folder is None:
        sheets = prepared_sheets(target, source)
    else:
        legacy = legacy_scout(pilot_folder, video, number)
        target.mkdir(parents=True, exist_ok=True)
        moments = [frame["seconds"] for frame in legacy["frames"]]
        prepare_sheet(target, number, video, source, "scout", moments)
        rebased = review_index(target, source)
        require(rebased, f"第 {number:03} 集没有从当前原片重建的联系表")
        sheets = {"scout": {**rebased, "index_sha256": legacy["index_sha256"]}}
    require(sheets, f"第 {number:03} 集联系表缺失或已过期")
    signatures = {stem: item["image_sha256"] for stem, item in sheets.items()}
    fingerprint = sheets["scout"].get("index_sha256")
    path = target / "qwen_scout.json"
    if path.exists():
        try:
            data = read_json(path)
            if (data["source"] == source and data["model"] == QWEN
                    and data["sheets"] == signatures and data.get("index_sha256") == fingerprint
                    and (data["candidates"] or data.get("status") == "未找到候选")):
                return False
        except (OSError, ValueError, KeyError, TypeError):
            pass
    provenance = {"episode": number, "source": source, "model": QWEN,
                  "image_sha256": signatures["scout"], "index_sha256": fingerprint, "sheets": signatures}
    candidates = []
    for stem, sheet in sheets.items():
        try:
            image = target / f"{stem}.jpg"
            if pilot_folder is not None:
                rows = review_split_sheet(image, sheet["frames"], request_short_review)
            else:
                try:
                    rows = request_review(image, sheet["frames"])
                except (ReviewTruncated, ReviewFormatError):
                    rows = review_split_sheet(image, sheet["frames"], request_short_review)
        except (OSError, ValueError, KeyError, TypeError) as error:
            write_json(target / "qwen_error.json", {
                **provenance, "status": "截断" if isinstance(error, ReviewTruncated) else "粗查失败",
                "sheet": stem, "detail": str(error),
            })
            raise
        candidates.extend({**row, "sheet": stem} for row in rows)
    require(source == source_identity(video), f"第 {number:03} 集原片在粗查期间发生变化")
    status = "待回看" if candidates else "未找到候选"
    write_json(path, {**provenance, "status": status, "candidates": candidates})
    (target / "qwen_error.json").unlink(missing_ok=True)
    return True


def request_short_review(image, frames):
    return request_review(image, frames, short=True)


def review_prompt(frames, short):
    cells = "、".join(frame["cell"] for frame in frames)
    count = min(3 if short else 6, len(frames))
    line_format = "类别|画面观察" if len(frames) == 1 else "格号|类别|画面观察"
    prompt = (
        f"为 3D 资产取证选动漫镜头。可用格号 {cells}。最多 {count} 条，每格描述不超过 24 字，"
        f"优先轮廓和场地清晰、具有不同用途的格子。每行格式：{line_format}。"
        "类别：地点、角色、妖兽、器物、事件。只写可见内容，忽略片头片尾和身份猜测。"
        f"没有可用格时只输出 {NO_CANDIDATES}。"
    )
    return prompt, 240 if short else 512


def request_review(image, frames, *, short=False):
    encoded = base64.b64encode(image.read_bytes()).decode("ascii")
    prompt, token_budget = review_prompt(frames, short)
    payload = {
        "model": QWEN, "temperature": 0.1, "max_tokens": token_budget,
        "chat_template_kwargs": {"enable_thinking": False},
        "messages": [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encoded}"}},
            {"type": "text", "text": prompt},
        ]}],
    }
    request = urllib.request.Request(QWEN_URL, json.dumps(payload).encode(), {"Content-Type": "application/json"})
    local = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with local.open(request, timeout=210) as response:
        choices = json.load(response)["choices"]
    require(choices, "Qwen 没有返回候选回复")
    return parse_review(choices[0], frames, allow_empty=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("command", choices=("prepare", "review"))
    parser.add_argument("first", type=int, metavar="起始集")
    parser.add_argument("last", type=int, metavar="结束集")
    args = parser.parse_args()
    try:
        first_allowed = 18 if args.command == "prepare" else 1
        require(first_allowed <= args.first <= args.last <= 202, f"集数范围须在 {first_allowed:03}～202")
        sources = inventory(args.root / SOURCES)
        chapters = novel_index(args.root / "assets/novel") if args.command == "prepare" else None
        failures = 0
        for number in range(args.first, args.last + 1):
            try:
                require(number in sources, f"第 {number:03} 集原片缺失")
                target = args.root / CATALOG / "episodes" / f"{number:03}"
                if args.command == "prepare":
                    prepare_episode(target, number, sources[number], chapters)
                    result = "待核联系表和台词候选就绪"
                else:
                    pilot = args.root / PILOT / "episodes" / f"{number:03}" if number <= 17 else None
                    wrote = review_episode(target, number, sources[number], pilot_folder=pilot)
                    result = "Qwen 候选已登记" if wrote else "复用已有 Qwen 候选"
                print(f"{number:03} {result}", flush=True)
            except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
                failures += 1
                print(f"{number:03} 处理失败 {error}", file=sys.stderr, flush=True)
        return int(bool(failures))
    except (OSError, ValueError, ImportError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    sys.exit(main())
