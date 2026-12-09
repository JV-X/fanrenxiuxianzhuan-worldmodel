#!/usr/bin/env python3
import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import subprocess


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
UNITY = ROOT / "unity-client"
PILOT = ROOT / "assets/production/s4_common_kit/crowd/visual-pilot/realistic-crowd-pilot/hem-fall-repair/short-tunic"
MOTIONS = ROOT / "assets/production/s0_benchmarks/unity-input/Motions"


def read_json(path):
    return json.loads(path.read_bytes())


def staged_sources():
    for name in ("CrowdClothProbe", "CrowdMotionCheck", "CrowdSlopeGrounding"):
        yield HERE / f"{name}.cs", f"Assets/Scripts/{name}.cs"
    for name in ("S0ShoeIk", "S0Ragdoll", "S0HitTransition", "S4CrowdHemClearance", "S4CrowdTunicCollision"):
        yield UNITY / f"Assets/Scripts/{name}.cs", f"Assets/Scripts/{name}.cs"
    yield UNITY / "Assets/Editor/S0HumanoidPose.cs", "Assets/Editor/S0HumanoidPose.cs"
    for name in ("TunicAudit", "TunicBuild", "TunicCapture"):
        folder = "Editor" if name == "TunicBuild" else "Scripts"
        yield HERE / f"short_tunic/{name}.cs", f"Assets/{folder}/{name}.cs"
    for folder in ("Packages", "ProjectSettings", "Assets/Settings"):
        for path in sorted((UNITY / folder).iterdir()):
            if path.is_file() and not path.name.startswith("."):
                yield path, f"{folder}/{path.name}"
    yield UNITY / "Assets/Settings.meta", "Assets/Settings.meta"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def stage(project, relative, payload):
    where = project / relative
    require(where.resolve().is_relative_to(project) and not where.is_symlink(), f"验收工程路径无效：{where}")
    where.parent.mkdir(parents=True, exist_ok=True)
    if not where.is_file() or where.read_bytes() != payload:
        where.write_bytes(payload)


def executable(app):
    name = subprocess.check_output(["/usr/libexec/PlistBuddy", "-c", "Print :CFBundleExecutable",
                                    str(app / "Contents/Info.plist")], text=True).strip()
    require(name and Path(name).name == name, "独立包可执行文件名称无效。")
    return app / "Contents/MacOS" / name


def bundle_sha256(app):
    digest = sha256()
    for path in sorted(app.rglob("*")):
        if path.is_file():
            digest.update(path.relative_to(app).as_posix().encode() + b"\0")
            digest.update(sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def check_report(report, inputs, metal):
    require(report["graphics"] == ("Metal" if metal else "Null") and report["standalone"] == metal,
            "Unity 运行环境与验收阶段不符。")
    motions = inputs["motions"]
    expected = [{**motion, "samples": motion.get("samples", 0)} for motion in motions]
    actual = [{key: motion[key] for key in expected[0]} for motion in report["motions"]]
    require(actual == expected, "报告的四项动作与输入不符。")
    require(len(report["levels"]) == len(inputs["levels"]), "报告缺少选中档位。")
    for row, expected in zip(report["levels"], inputs["levels"], strict=True):
        require({key: row[key] for key in expected} == expected, "报告模型与输入指纹不符。")
        require([surface["slopeDegrees"] for surface in row["surfaces"]] == [0, 13], "缺少两种地面回执。")
        for surface in row["surfaces"]:
            require(len(surface["gaits"]) == 3, "缺少待机、走或跑回执。")
            label = f"{row['asset']} {surface['slopeDegrees']:.0f}°"
            for gait, motion in zip(surface["gaits"], motions[:3], strict=True):
                require(gait["action"] == motion["action"] and gait["samples"] == motion["samples"] and
                        gait["penetrated"] == gait["supportGap"] == 0 and
                        -.03 <= gait["minimumHeight"] <= gait["maximumHeight"] <= .04 and
                        (motion["action"] == "idle" or gait["shoeTravel"] > .1), f"脚底支撑未通过：{label} {motion['action']}")
                if metal:
                    pictures = gait.get("pictures", [])
                    require(len(pictures) == 3 and all(Path(name).name == name and name.endswith(".png")
                                                       for name in pictures),
                            f"缺少 {label} {gait['action']} 姿态图")
            fall = surface["fall"]
            fitted_shapes = 12 if inputs.get("skinNames") == ["S4_Base"] else 7
            require(fall["bodies"] == 12 and fall["fittedShapes"] == fitted_shapes and fall["boots"] == 2 and
                    fall["simulatedSteps"] == 360 and fall["finalContacts"] >= 2 and
                    math.isclose(fall["handoffSeconds"], .752, abs_tol=.0001) and
                    0 <= fall["handoffShift"] < .005 and 0 <= fall["handoffAngle"] < 1 and
                    fall["inheritedSpeed"] > .05 and fall["hipsDrop"] > .18 and
                    0 <= fall["restAngle"] < 35 and fall["lowestDuring"] >= -.045 and fall["lowestRest"] >= -.045,
                    f"受击落地未通过：{label} {fall}")
            if metal:
                name = fall.get("picture", "")
                require(Path(name).name == name and name.endswith(".png"), f"缺少 {label} 受击实拍")
            print(f"{label} 脚底已检查 {sum(motion['samples'] for motion in motions[:3])} 帧，"
                  f"最终接地 {fall['finalContacts']} 处，最低点 {fall['lowestRest'] * 100:.2f} 厘米")


def run(args, output):
    source = args.source.resolve()
    project = output / "project"
    app = output / "S4CrowdShortTunic.app"
    require(not project.is_symlink() and not app.is_symlink(), "输出工程和独立包须使用实际目录。")
    inputs = read_json(HERE / "short_tunic/inputs.json")
    if args.inputs is not None:
        model = read_json(args.inputs)
        require([level["asset"] for level in model["levels"]] == ["LOD0", "LOD1", "LOD2"],
                "短衣输入须依次提供 LOD0、LOD1 和 LOD2。")
        require(model["skinNames"] in (["S4_Base"], ["S4_Base", "S4_Eyes", "S4_Hair"]),
                "短衣输入的蒙皮分件不符合约定。")
        inputs.update(levels=model["levels"], skinNames=model["skinNames"])
    payloads = {}
    for level in inputs["levels"]:
        filename = level["asset"] + ".glb"
        payload = (source / filename).read_bytes()
        require(sha256(payload).hexdigest() == level["sourceSha256"], f"短衣指纹不符：{filename}")
        if args.lod is None or level["asset"] == f"LOD{args.lod}":
            payloads[f"Assets/Pilot/{filename}"] = payload
    if args.lod is not None:
        inputs["levels"] = [inputs["levels"][args.lod]]
    for motion in inputs["motions"]:
        filename = motion["action"] + ".fbx"
        payload = (MOTIONS / filename).read_bytes()
        require(sha256(payload).hexdigest() == motion["sourceSha256"], f"动作指纹不符：{filename}")
        payloads[f"Assets/Motions/{filename}"] = payload
    payloads.update((target, path.read_bytes()) for path, target in staged_sources())
    inputs_path = output / "inputs.json"
    encoded = (json.dumps(inputs, indent=2) + "\n").encode()
    build_receipt = output / "build-receipt.json"
    source_signature = {name: sha256(payload).hexdigest() for name, payload in payloads.items()}
    source_signature["inputs.json"] = sha256(encoded).hexdigest()

    if args.phase != "play-player":
        for path, payload in payloads.items():
            stage(project, path, payload)
        stage(output, "inputs.json", encoded)
    if args.phase == "prepare":
        print(f"短衣三档和四项动作的指纹均已确认。独立工程 {project}")
        return

    is_metal = args.phase == "play-player"
    report = output / ("metal.json" if is_metal else "headless.json")
    if args.phase == "build-player":
        build_receipt.unlink(missing_ok=True)
    elif not is_metal:
        report.unlink(missing_ok=True)
    if is_metal:
        require(read_json(build_receipt) == {"inputs": source_signature, "bundle": bundle_sha256(app)},
                "播放器与当前输入或构建文件不一致，请重建。")
        report.unlink(missing_ok=True)
        subprocess.run([str(executable(app)), "-force-metal", "-screen-fullscreen", "0", "-screen-width", "1280",
                        "-screen-height", "720", "-tunicReport", str(report), "-logFile", str(output / "metal.log")],
                       timeout=240, check=True)
    else:
        build = args.phase == "build-player"
        subprocess.run(["unity", "run", str(project), "--timeout", "900", "--log-file",
                        str(output / f"{args.phase}.log"), "--no-tail", "--", "-nographics", "-job-worker-count", "1",
                        "-executeMethod", f"TunicBuild.{'Build' if build else 'Headless'}", "-tunicInputs", str(inputs_path),
                        "-tunicReport", str(report), "-tunicApp", str(app)], check=True)
        if build:
            require(executable(app).is_file(), "构建结果缺少 Mac 播放器。")
            build_receipt.write_text(json.dumps({"inputs": source_signature, "bundle": bundle_sha256(app)}, indent=2) + "\n")
            print(f"短衣独立包构建完成 {app}")
            return
    result = read_json(report)
    check_report(result, inputs, is_metal)
    if is_metal:
        for level in result["levels"]:
            for surface in level["surfaces"]:
                pictures = [surface["fall"]["picture"]]
                for gait in surface["gaits"]:
                    require(len(gait["pictures"]) == 3, f"缺少 {gait['action']} 姿态图。")
                    pictures.extend(gait["pictures"])
                for filename in pictures:
                    require(Path(filename).name == filename and filename.endswith(".png"), "动作图片文件名无效。")
                    png = (output / filename).read_bytes()
                    require(png.startswith(b"\x89PNG\r\n\x1a\n") and
                            int.from_bytes(png[16:20], "big") == 1280 and int.from_bytes(png[20:24], "big") == 720,
                            f"缺少有效 Metal 动作图：{filename}")


def main():
    parser = argparse.ArgumentParser(description="群演独立短衣复跑验收")
    phase = parser.add_mutually_exclusive_group()
    for name in ("prepare", "headless", "build-player", "play-player"):
        phase.add_argument(f"--{name}", dest="phase", action="store_const", const=name)
    parser.set_defaults(phase="prepare")
    parser.add_argument("--lod", type=int, choices=(0, 1, 2), help="仅运行指定档位，默认三档")
    parser.add_argument("--source", type=Path, default=PILOT, help="包含三档 GLB 的目录")
    parser.add_argument("--inputs", type=Path, help="其他短衣母型的三档指纹、三角面数与蒙皮分件")
    parser.add_argument("--output", type=Path, default=PILOT / "unity-validation", help="验收工程及回执目录")
    args = parser.parse_args()
    output = args.output.resolve()
    lock = output / ".run-lock"
    try:
        require(output != args.source.resolve() and not output.is_relative_to(UNITY),
                "请使用独立的验收输出目录。")
        require(args.inputs is None or output != (PILOT / "unity-validation").resolve(),
                "其他母型须通过 --output 指定独立的验收目录。")
        output.mkdir(parents=True, exist_ok=True)
        lock.mkdir()
        try:
            run(args, output)
        finally:
            lock.rmdir()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        parser.exit(1, f"短衣验收失败：{error}\n")


if __name__ == "__main__":
    main()
