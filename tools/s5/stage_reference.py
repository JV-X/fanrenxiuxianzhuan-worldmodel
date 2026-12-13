"""把本机 Python 和已验收的 M2 权重装进 Unity 包，隔离复验离线启动。"""

from argparse import ArgumentParser
from hashlib import file_digest
import json
from pathlib import Path
import platform
from shutil import copy2
import subprocess
import sys
from tempfile import TemporaryDirectory

from tools.s3.stage_runtime import copy_runtime
from worldmodel.ml.m2_water_native import build as build_water
from worldmodel.ml.m2_weather_native import build as build_weather
from worldmodel.runtime.s3_playtest import CHECKPOINTS
from worldmodel.runtime.s5_release import M1_TERRAIN_FILE, parse_acceptance, verify_loaded_weights, verify_m1_terrain


def check(runtime, *, candidate=False):
    requests = [
        {"op": "start", "seed": 7493989779944605365, "ruleset": "m2", "active_radius": 0, "flat_ground": 0,
         "m2_world": {"geography": True, "player_sense": {}}, "m2_field": {"base_spirit": .8}},
        {"op": "step", "m2_actions": [{"kind": "initiate_practice"}]},
        {"op": "step", "meditate": True, "ticks": 60},
        {"op": "step", "m2_actions": [{"kind": "probe_spirit"}]},
    ]
    weights = runtime / "weights"
    backend = ["--weights", weights, "--acceptance", weights / "S5-4验收.json"] if candidate else ["--reference"]
    with TemporaryDirectory(prefix="s5-reference-home-") as user_directory:
        env = {"PATH": "/usr/bin:/bin", "HOME": user_directory, "CXX": "/s5-build-tools-unavailable",
               "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1"}
        result = subprocess.run(
            [runtime / "python/bin/python3.12", "-u", "-m", "worldmodel.runtime.s5_playtest", *backend],
            input="".join(json.dumps(request) + "\n" for request in requests), cwd=runtime, env=env,
            text=True, capture_output=True, check=True, timeout=120,
        )
        m1_opened = None
        if candidate:
            subprocess.run(
                [runtime / "python/bin/python3.12", "-c",
                 "from pathlib import Path\n"
                 "from worldmodel.ml.m2_water_native import NativeWater, release_water\n"
                 "from worldmodel.ml.m2_weather_native import NativeWeather, release_weather\n"
                 "assert Path('worldmodel/ml/m2-water.dylib').is_file()\n"
                 "assert Path('worldmodel/ml/m2-weather.dylib').is_file()\n"
                 "assert isinstance(release_water(), NativeWater)\n"
                 "assert isinstance(release_weather(), NativeWeather)"],
                cwd=runtime, env=env, text=True, capture_output=True, check=True, timeout=60,
            )
            result_m1 = subprocess.run(
                [runtime / "python/bin/python3.12", "-u", "-m", "worldmodel.runtime.s5_playtest",
                 *backend, "--m1-layout"],
                input=json.dumps({"op": "start", "seed": 4611686020453509204, "active_radius": 0}) + "\n",
                cwd=runtime, env=env, text=True, capture_output=True, check=True, timeout=60,
            )
            m1_opened = json.loads(result_m1.stdout)
    replies = [json.loads(line) for line in result.stdout.splitlines()]
    for reply in replies:
        if not reply["ok"]:
            raise ValueError(f"离线 M2 参考动作未成功（{reply.get('error')}）")
    opened, initiated, breathed, advanced = (reply["snapshot"] for reply in replies)
    initial_action, = initiated["m2_results"]
    action, = advanced["m2_results"]
    modules = {key: f"m2-{key.lower()}" if candidate else "reference" for key in ("G", "A", "B", "C", "D", "T")}
    if m1_opened is not None:
        snapshot = m1_opened.get("snapshot", {})
        if (not m1_opened["ok"] or snapshot.get("modules") != modules or not snapshot.get("collision_ready")
                or abs(snapshot.get("base_collision_height", 0.) - 54.960235357284546) > 1e-5):
            raise ValueError("离线包未能加载 M1 第八组的原始碰撞地图")
    generator = "m2-g" if candidate else "reference"
    if (opened["ruleset"] != "m2" or opened["seed"] != requests[0]["seed"] or opened["cultivation"]["realm"] != 0
            or opened["modules"] != modules or opened["next_generator"] != generator or advanced["tick"] != 62
            or initial_action["kind"] != "initiate_practice" or not initial_action["applied"]
            or initiated["cultivation"]["realm"] != 1 or initiated["cultivation"]["mana"] != 0.
            or action["kind"] != "probe_spirit" or not action["applied"] or action["mana_spent"] <= 0
            or advanced["cultivation"]["mana"] >= breathed["cultivation"]["mana"]):
        raise ValueError("离线 M2 模式、引气吐纳或神识实扣灵力不一致")


def copy_candidate(root, receipt, target):
    raw = receipt.read_bytes()
    weights = parse_acceptance(raw)
    target.mkdir()
    copied = {}
    for cluster in weights:
        source = root / f"{cluster}.safetensors"
        output = copy2(source, target / source.name)
        with output.open("rb") as handle:
            digest = file_digest(handle, "sha256").hexdigest()
        copied[cluster] = {"sha256": digest, "bytes": output.stat().st_size}
    verify_loaded_weights(weights, copied)
    terrain = target / M1_TERRAIN_FILE
    copy2(Path("assets/training/s2") / CHECKPOINTS["G"][1], terrain)
    verify_m1_terrain(terrain)
    (target / "S5-4验收.json").write_bytes(raw)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    parser.add_argument("--weights", type=Path)
    parser.add_argument("--acceptance", type=Path)
    args = parser.parse_args()
    if (args.weights is None) != (args.acceptance is None):
        parser.error("候选包须同时提供 --weights 和 --acceptance")
    candidate = args.weights is not None
    if platform.system() != "Darwin" or platform.machine() != "arm64" or sys.version_info[:2] != (3, 12):
        parser.error("M2 离线包需要 Apple Silicon 和 CPython 3.12")
    data = args.app.resolve() / "Contents/Resources/Data"
    if not data.is_dir():
        parser.error("请提供已构建的 Unity macOS .app")
    target = data / "StreamingAssets/S5Runtime"
    target.parent.mkdir(exist_ok=True)
    if target.exists():
        parser.error("请提供未暂存过 S5Runtime 的构建目录")
    with TemporaryDirectory(prefix=".s5-reference-", dir=target.parent) as stage:
        runtime = Path(stage) / "S5Runtime"
        copy_runtime(runtime)
        if candidate:
            build_water(runtime / "worldmodel/ml/m2-water.dylib")
            build_weather(runtime / "worldmodel/ml/m2-weather.dylib")
            copy_candidate(args.weights, args.acceptance, runtime / "weights")
        else:
            (runtime / "reference-only").touch()
        check(runtime, candidate=candidate)
        runtime.rename(target)
    print(f"已装入并验真 M2 离线运行环境 {target}")


if __name__ == "__main__":
    main()
