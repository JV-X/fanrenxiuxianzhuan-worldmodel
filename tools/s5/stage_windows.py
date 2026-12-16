"""把 Windows x64 嵌入式 Python 3.12、依赖与已验收的 M2 权重装入 Unity Windows 离线包。"""

from argparse import ArgumentParser
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import urllib.request
from zipfile import ZipFile

from tools.s3.stage_runtime import EXCLUSIONS, PROJECT
from tools.s5.stage_reference import copy_candidate

PYTHON_VERSION = "3.12.10"
PYTHON_EMBED_URL = f"https://www.python.org/ftp/python/{PYTHON_VERSION}/python-{PYTHON_VERSION}-embed-amd64.zip"
WINDOWS_REQUIREMENTS = ("numpy==2.5.5", "safetensors==0.8.0")


def download_embed_python(cache_path: Path) -> Path:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    if cache_path.is_file() and cache_path.stat().st_size > 1_000_000:
        return cache_path
    with TemporaryDirectory(prefix="win-py-dl-", dir=cache_path.parent) as temp:
        partial = Path(temp) / cache_path.name
        with urllib.request.urlopen(PYTHON_EMBED_URL, timeout=120) as response, partial.open("wb") as out:
            shutil.copyfileobj(response, out)
        partial.replace(cache_path)
    return cache_path


def stage_windows_python(destination: Path, cache_path: Path) -> None:
    archive = download_embed_python(cache_path)
    destination.mkdir(parents=True, exist_ok=True)
    with ZipFile(archive) as package:
        package.extractall(destination)
    (destination / "python312._pth").write_text(
        "python312.zip\n.\n..\nLib/site-packages\nimport site\n",
        encoding="ascii",
    )
    packages = destination / "Lib/site-packages"
    packages.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "uv", "pip", "install",
            "--target", str(packages),
            "--python-version", "3.12",
            "--python-platform", "x86_64-pc-windows-msvc",
            "--only-binary", ":all:",
            *WINDOWS_REQUIREMENTS,
        ],
        check=True,
        timeout=300,
    )
    for unwanted in packages.rglob("__pycache__"):
        shutil.rmtree(unwanted, ignore_errors=True)
    for unwanted in packages.rglob("*.pyc"):
        unwanted.unlink(missing_ok=True)


def verify_staged_windows(runtime: Path) -> None:
    required_files = [
        runtime / "python/python.exe",
        runtime / "python/python312.dll",
        runtime / "python/python312.zip",
        runtime / "python/python312._pth",
        runtime / "worldmodel/runtime/s5_playtest.py",
        runtime / "weights/S5-4验收.json",
    ]
    for path in required_files:
        if not path.is_file():
            raise ValueError(f"Windows 离线运行环境缺少文件：{path}")
    site_packages = runtime / "python/Lib/site-packages"
    if not list(site_packages.glob("numpy/**/*.pyd")):
        raise ValueError("Windows site-packages 缺少 numpy Windows 二进制扩展 (.pyd)")
    if not list(site_packages.glob("safetensors/**/*.pyd")):
        raise ValueError("Windows site-packages 缺少 safetensors Windows 二进制扩展 (.pyd)")

    # 在宿主机上用纯 NumPy/Safetensors（禁用 mlx 与 macOS 原生库）验证暂存目录中的代码和权重可完整运行。
    probe = (
        "import sys, shutil, tempfile, json\n"
        "from pathlib import Path\n"
        "sys.modules['mlx'] = None\n"
        "sys.modules['mlx.core'] = None\n"
        "sys.modules['mlx.nn'] = None\n"
        "sys.platform = 'linux'\n"
        "from worldmodel.ml.m2_backends import candidate_service\n"
        "from worldmodel.runtime.s5_release import M1_TERRAIN_FILE, accepted_weights, verify_loaded_weights, verify_m1_terrain\n"
        "from worldmodel.ml.model_chunk_g import ChunkGenerator\n"
        "weights = Path('weights')\n"
        "expected = accepted_weights(weights / 'S5-4验收.json')\n"
        "service, trace = candidate_service(weights, lock_backends=True)\n"
        "verify_loaded_weights(expected, trace.summary(sample_limit=0)['checkpoints'])\n"
        "s0 = service.handle({'op': 'start', 'seed': 7493989779944605365, 'ruleset': 'm2', 'active_radius': 0, 'flat_ground': 0,"
        " 'm2_world': {'geography': True, 'player_sense': {}}, 'm2_field': {'base_spirit': 0.8}})\n"
        "s1 = service.handle({'op': 'step', 'm2_actions': [{'kind': 'initiate_practice'}]})\n"
        "s2 = service.handle({'op': 'step', 'meditate': True, 'ticks': 60})\n"
        "s3 = service.handle({'op': 'step', 'm2_actions': [{'kind': 'probe_spirit'}]})\n"
        "service.close()\n"
        "assert s0['ruleset'] == 'm2' and s1['cultivation']['realm'] == 1\n"
        "assert s2['cultivation']['mana'] > 0 and s3['cultivation']['mana'] < s2['cultivation']['mana']\n"
        "m1_path = weights / M1_TERRAIN_FILE\n"
        "verify_m1_terrain(m1_path)\n"
        "svc2, _ = candidate_service(weights, m1_layout=True, m1_terrain=ChunkGenerator.load(m1_path), lock_backends=True)\n"
        "sm1 = svc2.handle({'op': 'start', 'seed': 4611686020453509204, 'active_radius': 0})\n"
        "svc2.close()\n"
        "assert abs(sm1['base_collision_height'] - 54.960235357284546) < 1e-5\n"
        "print('WINDOWS_RUNTIME_STAGE_VERIFIED')\n"
    )
    with TemporaryDirectory(prefix="s5-win-verify-") as user_directory:
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": user_directory,
            "CXX": "/s5-build-tools-unavailable",
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        result = subprocess.run(
            [sys.executable, "-c", probe],
            cwd=runtime,
            env=env,
            text=True,
            capture_output=True,
            check=True,
            timeout=120,
        )
        if "WINDOWS_RUNTIME_STAGE_VERIFIED" not in result.stdout:
            raise ValueError(f"Windows 离线代码与权重自检未通过：{result.stdout}\n{result.stderr}")


def find_data_dir(build_dir: Path) -> Path:
    candidates = sorted(path for path in build_dir.iterdir() if path.is_dir() and path.name.endswith("_Data"))
    if len(candidates) != 1:
        raise ValueError(f"在构建目录中未找到唯一的 *_Data 目录：{build_dir} -> {candidates}")
    return candidates[0]


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("build_dir", type=Path, help="Unity Windows 构建输出目录（包含 .exe 与 *_Data）")
    parser.add_argument("--weights", type=Path, required=True, help="六簇正式权重目录")
    parser.add_argument("--acceptance", type=Path, required=True, help="S5-4 总验通过回执 JSON")
    args = parser.parse_args()

    build_dir = args.build_dir.resolve()
    data_dir = find_data_dir(build_dir)
    streaming = data_dir / "StreamingAssets"
    streaming.mkdir(exist_ok=True)
    target = streaming / "S5Runtime"
    if target.exists():
        parser.error(f"请提供未暂存过 S5Runtime 的构建目录：{target}")

    cache_path = PROJECT / f"assets/cache/python/python-{PYTHON_VERSION}-embed-amd64.zip"
    with TemporaryDirectory(prefix=".s5-win-", dir=streaming) as stage:
        runtime = Path(stage) / "S5Runtime"
        runtime.mkdir()
        stage_windows_python(runtime / "python", cache_path)
        shutil.copytree(
            PROJECT / "worldmodel",
            runtime / "worldmodel",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "tests", "test", "*.a", "*.dylib", "include"),
        )
        copy_candidate(args.weights, args.acceptance, runtime / "weights")
        verify_staged_windows(runtime)
        runtime.rename(target)
    print(f"已装入并验真 Windows x64 M2 离线运行环境 {target}")


if __name__ == "__main__":
    main()
