"""以 S2 路线 A 的交付配置启动 Unity 试玩服务。"""

import argparse
from contextlib import redirect_stdout
import os
from pathlib import Path
import sys

from worldmodel.ml.backends import register_checkpoints
from worldmodel.runtime.service import SimulationService, serve
from worldmodel.runtime.s3_layout import decorate


CHECKPOINTS = {
    "A": ("weather", "stage-a-r6/stage-a.safetensors"),
    "B": ("forces", "stage-b-direct-r3/stage-b.safetensors"),
    "C": ("matter", "stage-c-closeout-drying.json"),
    "G": ("terrain", "chunk-g-direct-r2/chunk-g.safetensors"),
    "T": ("fast", "timeskip-capacity-r7-burn/time-skip.safetensors"),
}
NATIVE = "stage-a-r6/stage-a-native.dylib"
SURFACE_NATIVE = "surface-matter-native.dylib"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--weights", type=Path, default=Path("assets/training/s2"))
    parser.add_argument("--reference", action="store_true", help="仅启动参考后端")
    parser.add_argument("--layout", action="store_true", help="加入 S3 试玩摆位")
    args = parser.parse_args()
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    output = sys.stdout
    with redirect_stdout(sys.stderr):
        backends, defaults = {}, {}
        if not args.reference:
            root = args.weights.resolve()
            native = root / NATIVE
            if not native.is_file():
                parser.error(f"缺少正式环境模块：{native}")
            os.environ["WORLDMODEL_STAGE_A_NATIVE"] = str(native)
            surface = root / SURFACE_NATIVE
            if surface.is_file():
                os.environ["WORLDMODEL_SURFACE_NATIVE"] = str(surface)
            specs = [f"{stage}:{name}={root / path}" for stage, (name, path) in CHECKPOINTS.items()]
            try:
                backends = register_checkpoints(specs, device="cpu", environment_device="cpu")
            except ValueError as error:
                parser.error(str(error))
            defaults = {stage: name for stage, (name, _) in CHECKPOINTS.items()}
        service = SimulationService(backends=backends, default_backends=defaults,
                                    decorate_generators=decorate if args.layout else None)
        try:
            serve(service, sys.stdin, output)
        finally:
            service.close()


if __name__ == "__main__":
    main()
