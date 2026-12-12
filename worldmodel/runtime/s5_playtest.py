"""运行 M2 Unity 客户端共用的正式 NDJSON 入口。"""

from argparse import ArgumentParser
from contextlib import redirect_stdout
from pathlib import Path
import sys

from worldmodel.runtime.service import SimulationService, serve


def main(argv=None):
    parser = ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--reference', action='store_true', help='使用参考世界')
    source.add_argument('--weights', type=Path, help='使用六簇权重目录')
    parser.add_argument('--m1-layout', action='store_true', help='沿用 M1 第八组的实机地图布局')
    parser.add_argument('--step-timings', action='store_true')
    args = parser.parse_args(argv)
    sys.stdin.reconfigure(encoding='utf-8')
    sys.stdout.reconfigure(encoding='utf-8')
    output = sys.stdout
    with redirect_stdout(sys.stderr):
        try:
            if args.reference:
                from worldmodel.runtime.s3_layout import decorate

                service = SimulationService(decorate_generators=decorate if args.m1_layout else None)
            else:
                from worldmodel.ml.m2_backends import candidate_service

                service, _ = candidate_service(args.weights, m1_layout=args.m1_layout)
        except (OSError, ValueError) as error:
            parser.error(str(error))
        try:
            serve(service, sys.stdin, output, measure_steps=args.step_timings)
        finally:
            service.close()


if __name__ == '__main__':
    main()
