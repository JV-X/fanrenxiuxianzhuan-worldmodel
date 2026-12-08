"""核对或验收山鸦三档的固定横枝与 12 度坡面栖落。"""

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
from time import monotonic

from inputs import contract_for, read_json, sha
from paths import AREA, INPUT, LEVELS, OUTPUT, ROOT, STUDY, SURFACES, TOOLS, local_input

SETTINGS = ROOT / "unity-client"
EXECUTABLE = Path("CrowPerch.app/Contents/MacOS/CrowPerch")
FRAMES = (0, 51, 69, 108)


@contextmanager
def review_lock(output):
    output.mkdir(parents=True, exist_ok=True)
    lock = output / ".run-lock"
    try:
        lock.mkdir()
    except FileExistsError:
        raise ValueError(f"另一栖落验收任务正在使用 {output}") from None
    try:
        yield
    finally:
        lock.rmdir()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def prepare_project(project, pack, contract):
    imports = project / "Assets/CrowPerch"
    editor = project / "Assets/Editor"
    imports.mkdir(parents=True, exist_ok=True)
    editor.mkdir(parents=True, exist_ok=True)
    for folder in ("Packages", "ProjectSettings", "Assets/Settings"):
        subprocess.run(["rsync", "-a", "--exclude", "PackageManagerSettings.asset",
                        f"{SETTINGS / folder}/", f"{project / folder}/"], check=True)
    shutil.copy2(SETTINGS / "Assets/Settings.meta", project / "Assets/Settings.meta")
    shutil.copy2(TOOLS / "CrowPerchBuild.cs", editor)
    shutil.copy2(TOOLS / "CrowPerchTrial.cs", imports)
    for file, expected in contract["assets"].items():
        destination = imports / file
        shutil.copy2(pack / file, destination)
        if sha(destination) != expected:
            raise ValueError(f"{file} 在构建准备期间有变动，请重新核对输入")
    write_json(imports / "inputs.json", contract)


def publish_player(staging, package):
    if not package.exists():
        staging.rename(package)
        return
    backup = Path(tempfile.mkdtemp(prefix=".previous-player-", dir=package.parent))
    previous = backup / package.name
    try:
        package.rename(previous)
    except OSError:
        backup.rmdir()
        raise
    try:
        staging.rename(package)
    except OSError:
        try:
            previous.rename(package)
        except OSError as error:
            raise ValueError(f"旧独立程序保存在 {previous}：{error}") from error
        backup.rmdir()
        raise
    shutil.rmtree(backup)


def build(pack, output, contract):
    project = output / "project"
    if project.is_symlink():
        raise ValueError(f"独立工程须是本地目录：{project}")
    prepare_project(project, pack, contract)
    started = monotonic()
    with tempfile.TemporaryDirectory(prefix=".build-", dir=output) as folder:
        package = Path(folder) / "player"
        package.mkdir()
        subprocess.run(["unity", "run", str(project), "--timeout", "480", "--log-file", str(output / "unity-editor.log"),
                        "--no-tail", "--", "-nographics", "-executeMethod", "CrowPerchBuild.Build",
                        "-crowPerchApp", str(package / "CrowPerch.app")], check=True)
        executable = package / EXECUTABLE
        if not executable.is_file() or not os.access(executable, os.X_OK):
            raise ValueError("Unity 未生成可运行的山鸦栖落程序")
        if contract_for(pack) != contract:
            raise ValueError("构建期间栖落输入有变动，请重新构建")
        write_json(package / "inputs.json", contract)
        write_json(package / "build-receipt.json", {
            "seconds": round(monotonic() - started, 2),
            "inputs_sha256": sha(package / "inputs.json"),
            "player_sha256": sha(executable),
        })
        publish_player(package, output / "player")
    print(f"已构建山鸦栖落独立程序。{output / 'player/CrowPerch.app'}")


def play(output, contract):
    package = output / "player"
    executable = package / EXECUTABLE
    input_path = package / "inputs.json"
    receipt = read_json(package / "build-receipt.json")
    if (read_json(input_path) != contract or receipt["inputs_sha256"] != sha(input_path)
            or receipt["player_sha256"] != sha(executable)):
        raise ValueError("独立程序、构建清单或当前输入指纹不符，请重新构建")
    report_path = output / "unity-perch-report.json"
    report_path.unlink(missing_ok=True)
    (output / "play-receipt.json").unlink(missing_ok=True)
    screenshots = [output / f"{level}-{surface}-{frame:03d}.png"
                   for level in LEVELS for surface in SURFACES for frame in FRAMES]
    for image in screenshots:
        image.unlink(missing_ok=True)
    started = monotonic()
    log = output / "unity-player.log"
    run = subprocess.run([str(executable), "-screen-fullscreen", "0", "-screen-width", "1280", "-screen-height", "720",
                          "-logFile", str(log), "-crowPerchOutput", str(output)], timeout=120)
    if not report_path.is_file():
        raise ValueError(f"独立程序未生成回执，退出码 {run.returncode}。{log}")
    report = read_json(report_path)
    if json.loads(report["inputs"]) != contract:
        raise ValueError("独立程序内嵌输入与外部清单不符")
    expected = [(lod, label, True) for lod in range(len(LEVELS)) for label in SURFACES]
    rows = [(row["lod"], row["surface"], row["pass"]) for row in report["rows"]]
    if (run.returncode or report["status"] != "PASS" or report["graphics"] != "Metal"
            or not report["standalone"] or rows != expected):
        raise ValueError(f"独立 Metal 验收未通过。{report.get('error') or ''} {report_path}")
    if any(not image.is_file() or image.stat().st_size == 0 for image in screenshots):
        raise ValueError(f"独立 Metal 缺少本轮实拍。{output}")
    write_json(output / "play-receipt.json", {
        "seconds": round(monotonic() - started, 2),
        "report_sha256": sha(report_path),
        "player_sha256": receipt["player_sha256"],
    })
    print(f"三档横枝及 12° 坡面独立 Metal 验收通过。{report_path}")


def main():
    parser = argparse.ArgumentParser(
        prog="bash tools/asset_pipeline/run_s4_beasts.sh --crow-perch",
        description=__doc__,
    )
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--check-inputs", dest="mode", action="store_const", const="check", help="仅核对并输出输入指纹")
    modes.add_argument("--build-only", dest="mode", action="store_const", const="build", help="仅构建独立程序")
    modes.add_argument("--play-only", dest="mode", action="store_const", const="play", help="仅回放已构建的独立程序")
    parser.add_argument("--inputs", type=Path, default=INPUT, help=f"样板输入，位于 {STUDY.relative_to(ROOT)}/output*")
    parser.add_argument("--output", type=Path, default=OUTPUT, help=f"本地回执目录，默认为 {OUTPUT.relative_to(ROOT)}")
    args = parser.parse_args()
    try:
        pack = local_input(args.inputs)
        output = args.output.resolve()
        if output.parent != AREA or not output.name.startswith(OUTPUT.name):
            raise ValueError(f"输出须位于 {AREA.relative_to(ROOT)}/{OUTPUT.name}*")
        contract = contract_for(pack)
        if args.mode == "check":
            print(json.dumps(contract, ensure_ascii=False, indent=2, sort_keys=True))
            return
        with review_lock(output):
            if args.mode == "build":
                build(pack, output, contract)
            else:
                play(output, contract)
    except (KeyError, OSError, ValueError, struct.error, subprocess.SubprocessError) as error:
        parser.exit(1, f"山鸦栖落验收失败：{error}\n")


if __name__ == "__main__":
    main()
