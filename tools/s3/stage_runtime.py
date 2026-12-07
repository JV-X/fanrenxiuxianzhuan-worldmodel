"""将已锁定的 S2 权重和本机 CPython 运行环境装入 S3 离线包。"""

import argparse
from hashlib import file_digest
import json
from pathlib import Path
import platform
import shutil
import site
import subprocess
import sys
from tempfile import TemporaryDirectory

from worldmodel.runtime.s3_playtest import CHECKPOINTS, NATIVE


PROJECT = Path(__file__).resolve().parents[2]
PACKAGES = ("mlx", "numpy", "safetensors")
EXCLUSIONS = shutil.ignore_patterns("__pycache__", "*.pyc", "tests", "test", "*.a", "include")


def copy_runtime(destination):
    base = Path(sys.base_prefix)
    python = destination / "python"
    (python / "bin").mkdir(parents=True)
    shutil.copy2(base / "bin/python3.12", python / "bin/python3.12")
    shutil.copytree(base / "lib/python3.12", python / "lib/python3.12", ignore=EXCLUSIONS)
    for binary in (base / "lib").glob("*.dylib"):
        shutil.copy2(binary, python / "lib" / binary.name)
    installed = Path(site.getsitepackages()[0])
    packages = python / "lib/python3.12/site-packages"
    for name in PACKAGES:
        shutil.copytree(installed / name, packages / name, ignore=EXCLUSIONS)
    for name in (*PACKAGES, "mlx_metal"):
        for metadata in installed.glob(f"{name}-*.dist-info"):
            shutil.copytree(metadata, packages / metadata.name)
    shutil.copytree(PROJECT / "worldmodel", destination / "worldmodel", ignore=EXCLUSIONS)


def copy_weights(source, destination):
    manifest = json.loads((source / "route-a-lean/weights-summary.json").read_text(encoding="utf-8"))
    entries = [entry for stage in CHECKPOINTS for entry in manifest["by_stage"][stage]["files"]]
    if len(entries) != 12 or sum(entry["bytes"] for entry in entries) != 2_029_432:
        raise ValueError("S2 权重清单与正式移交规格不符")
    for entry in entries:
        relative = Path(entry["path"])
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(f"无效权重路径：{relative}")
        original = source / relative
        with original.open("rb") as handle:
            digest = file_digest(handle, "sha256").hexdigest()
        if digest != entry["sha256"] or original.stat().st_size != entry["bytes"]:
            raise ValueError(f"S2 权重指纹不符：{relative}")
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original, target)
    for relative in (NATIVE, CHECKPOINTS["C"][1]):
        shutil.copy2(source / relative, destination / relative)
    shutil.copy2(source / "route-a-lean/weights-summary.json", destination / "weights-summary.json")


def check(root):
    request = '{"op":"start","seed":4611686020453509204,"active_radius":0}\n'
    process = subprocess.run(
        [root / "python/bin/python3.12", "-u", "-m", "worldmodel.runtime.s3_playtest", "--layout",
         "--weights", root / "weights"],
        cwd=root, env={"PATH": "/usr/bin:/bin", "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1"},
        text=True, input=request, capture_output=True, timeout=40, check=False,
    )
    if process.returncode:
        raise RuntimeError(process.stderr)
    result = json.loads(process.stdout)
    modules = result["snapshot"]["modules"]
    if any(modules[stage] != name for stage, (name, _) in CHECKPOINTS.items()):
        raise RuntimeError("离线 Python 未加载正式权重")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    parser.add_argument("--weights", type=Path, default=PROJECT / "assets/training/s2")
    args = parser.parse_args()
    if platform.system() != "Darwin" or platform.machine() != "arm64" or sys.version_info[:2] != (3, 12):
        parser.error("离线包需要 CPython 3.12 的 macOS Apple Silicon 构建环境")
    app = args.app.resolve()
    data = app / "Contents/Resources/Data"
    if not data.is_dir():
        parser.error("请提供已有的 Unity macOS .app")
    streaming = data / "StreamingAssets"
    streaming.mkdir(exist_ok=True)
    target = streaming / "S3Runtime"
    with TemporaryDirectory(prefix=".s3-runtime-", dir=streaming) as stage:
        root = Path(stage) / "S3Runtime"
        copy_runtime(root)
        copy_weights(args.weights, root / "weights")
        check(root)
        if target.exists():
            target.rename(Path(stage) / "previous-runtime")
        try:
            root.rename(target)
        except OSError:
            previous = Path(stage) / "previous-runtime"
            if previous.exists():
                previous.rename(target)
            raise
    print(f"已校验并装入离线运行环境：{target}")


if __name__ == "__main__":
    main()
