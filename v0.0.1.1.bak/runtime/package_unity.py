"""为 Unity 构建准备对应平台的内置推演程序与权重。"""

import argparse
from hashlib import file_digest
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import urllib.request
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
PYTHON_VERSION = "3.12.10"
REQUIREMENTS = ("numpy==2.2.6", "safetensors==0.6.2")
WEIGHTS = ("stage3/results/v2/genesis_g.safetensors", "stage4/results/world/world_f.json")


def command(*args):
    return subprocess.check_output(args, text=True).strip()


def mac_python(destination):
    interpreter = Path(command("uv", "python", "find", "3.12")).resolve()
    if not command(str(interpreter), "-c", "import platform; print(platform.machine())") == "arm64":
        raise ValueError("macOS 发行包需要 Apple 芯片的 Python 3.12")
    source = interpreter.parent.parent
    # Unity can change symlinks while copying StreamingAssets into the signed app.
    shutil.copytree(source, destination,
                    ignore=shutil.ignore_patterns("__pycache__", "test", "tests", "*.pyc"))
    packages = destination / "lib/python3.12/site-packages"
    subprocess.run(("uv", "pip", "install", "--target", str(packages), "--python-version", "3.12",
                    "--python-platform", "aarch64-apple-darwin", "--only-binary", ":all:", *REQUIREMENTS), check=True)
    return destination / "bin/python3.12"


def windows_python(destination):
    url = f"https://www.python.org/ftp/python/{PYTHON_VERSION}/python-{PYTHON_VERSION}-embed-amd64.zip"
    destination.mkdir()
    with tempfile.TemporaryDirectory(prefix="worldmodel-win-python-") as temp:
        archive = Path(temp) / "python.zip"
        with urllib.request.urlopen(url, timeout=45) as response, archive.open("wb") as out:
            shutil.copyfileobj(response, out)
        with ZipFile(archive) as package:
            package.extractall(destination)
    (destination / "python312._pth").write_text("python312.zip\n.\n../project\nLib/site-packages\nimport site\n",
                                                  encoding="ascii")
    packages = destination / "Lib/site-packages"
    subprocess.run(("uv", "pip", "install", "--target", str(packages), "--python-version", "3.12",
                    "--python-platform", "x86_64-pc-windows-msvc", "--only-binary", ":all:", *REQUIREMENTS), check=True)
    return destination / "python.exe"


def stage_assets(target, streaming_assets, neural_weights=None):
    if neural_weights is not None and not neural_weights.is_file():
        raise ValueError(f"缺少候选 F 权重：{neural_weights}")
    runtime = streaming_assets / "WorldRuntime"
    if runtime.exists():
        raise FileExistsError("构建暂存目录已存在，请使用新的目录")
    project = runtime / "project"
    project.mkdir(parents=True)
    for module in ("runtime", "stage2", "stage3", "stage4"):
        folder = project / module
        folder.mkdir()
        for path in (ROOT / module).glob("*.py"):
            if path.name != Path(__file__).name:
                shutil.copy2(path, folder)
    for name in WEIGHTS:
        path = project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, path)
    if neural_weights is not None:
        relative = "stage4/results/candidate/world_f.safetensors"
        installed = project / relative
        installed.parent.mkdir(parents=True)
        shutil.copy2(neural_weights, installed)
        with installed.open("rb") as stream:
            digest = file_digest(stream, "sha256").hexdigest()
        (project / "model-selection.json").write_text(json.dumps(
            {"neural_weights": relative, "sha256": digest}, ensure_ascii=False) + "\n", encoding="utf-8")
    interpreter = (mac_python if target == "macOS" else windows_python)(runtime / "python")
    if target == "macOS":
        response = subprocess.run((str(interpreter), "-B", "-m", "runtime.unity_service"), cwd=project,
                                  input=('{"op":"start","seed":37,"conditions":{"spawn_region":"pine_valley"}}\n'
                                         '{"op":"step","actions":[{"kind":"set_weather","goal":"rain"}]}\n'),
                                  capture_output=True, text=True, timeout=25, check=True)
        frames = [json.loads(line) for line in response.stdout.splitlines()]
        if len(frames) != 2 or not all(frame["ok"] for frame in frames):
            raise ValueError("随包推演环境未能创建并推进验证世界")
    print(f"{target} 资源已写入 {streaming_assets}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=("macOS", "Windows"))
    parser.add_argument("streaming_assets", type=Path)
    parser.add_argument("--neural-weights", type=Path)
    args = parser.parse_args()
    stage_assets(args.target, args.streaming_assets.resolve(), args.neural_weights)


if __name__ == "__main__":
    main()
