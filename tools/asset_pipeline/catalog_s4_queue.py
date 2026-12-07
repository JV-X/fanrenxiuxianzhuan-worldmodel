"""跟随本地转写进度，间隔轮询待粗查集数，并与 S2 GPU 运行错峰。"""

import argparse
import fcntl
import subprocess
import time
from pathlib import Path

from .catalog_s0 import ROOT
from .catalog_s4 import CATALOG, SOURCES, current_transcript, inventory, source_identity
from .catalog_s4_review import novel_index, prepare_episode, review_episode


PRIORITY = (
    *range(152, 177), *range(88, 114), *range(177, 203),
    *range(18, 88), *range(114, 152),
)


def s2_using_gpu():
    processes = subprocess.check_output(["ps", "-axo", "command="], text=True)
    for line in processes.splitlines():
        arguments = line.split()
        if not arguments or not Path(arguments[0]).name.startswith("python"):
            continue
        if any(arg.startswith("worldmodel.") for arg in arguments) and any(
            f"--{option} gpu" in line or f"--{option}=gpu" in arguments
            for option in ("device", "environment-device")
        ):
            return True
    return False


def run_queue(root, first, last, *, interval, follow):
    episodes = root / CATALOG / "episodes"
    sources = inventory(root / SOURCES)
    chapters = novel_index(root / "assets/novel")
    pending = {number: 0 for number in PRIORITY if first <= number <= last}
    missing = sorted(pending.keys() - sources.keys())
    if missing:
        raise ValueError(f"找不到这些集数的原片：{missing}")
    failed = []
    last_wait = None
    while pending:
        if s2_using_gpu():
            wait = "S2 正在用 GPU，等待空档"
        else:
            ready = next(
                (number for number in pending
                 if current_transcript(episodes / f"{number:03}" / "transcript.json",
                                       number, source_identity(sources[number]))),
                None,
            )
            if ready is not None:
                last_wait = None
                target = episodes / f"{ready:03}"
                try:
                    prepare_episode(target, ready, sources[ready], chapters)
                    written = review_episode(target, ready, sources[ready])
                except (OSError, RuntimeError, TypeError, ValueError, KeyError) as error:
                    pending[ready] += 1
                    print(f"{ready:03} 粗查第 {pending[ready]} 次失败：{error}", flush=True)
                    if pending[ready] == 3:
                        failed.append(ready)
                        pending.pop(ready)
                    else:
                        # 把本集放到队尾，其他转写已完成的集数可以继续。
                        pending[ready] = pending.pop(ready)
                        time.sleep(12)
                    continue
                pending.pop(ready)
                print(f"{ready:03} {'完成粗查' if written else '复用粗查'}，剩余 {len(pending)} 集", flush=True)
                continue
            if not follow:
                print(f"转写待补：{sorted(pending)}", flush=True)
                return 1
            wait = f"等待后续转写，待粗查 {len(pending)} 集"
        if wait != last_wait:
            print(wait, flush=True)
            last_wait = wait
        time.sleep(interval)
    if failed:
        print(f"粗查失败待重跑：{sorted(failed)}", flush=True)
    return int(bool(failed))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first", type=int, metavar="起始集")
    parser.add_argument("last", type=int, metavar="结束集")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--interval", type=int, default=45, help="空队列和 S2 占用时的轮询间隔（秒）")
    parser.add_argument("--follow-transcripts", action="store_true", help="继续等待后台转写输出")
    args = parser.parse_args()
    if not 18 <= args.first <= args.last <= 202 or args.interval <= 0:
        parser.error("集数范围须为 18 至 202，且轮询间隔为正整数")
    catalog = args.root / CATALOG
    catalog.mkdir(parents=True, exist_ok=True)
    try:
        with (catalog / ".qwen-review.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                parser.exit(1, "当前已有一个 S4 粗查队列正在运行\n")
            raise SystemExit(run_queue(args.root, args.first, args.last, interval=args.interval,
                                       follow=args.follow_transcripts))
    except ValueError as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
