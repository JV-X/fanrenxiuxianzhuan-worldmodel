"""运行 M2 Unity 客户端共用的正式 NDJSON 入口。"""

from argparse import ArgumentParser
from contextlib import redirect_stdout
import os
from pathlib import Path
import sys

from worldmodel.runtime.service import SimulationService, serve


def main(argv=None):
    parser = ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--reference', action='store_true', help='使用参考世界')
    source.add_argument('--weights', type=Path, help='使用六簇权重目录')
    parser.add_argument('--acceptance', type=Path, help='核对随离线候选包提供的 S5-4 验收回执')
    parser.add_argument('--m1-layout', action='store_true', help='沿用 M1 第八组的实机地图布局')
    parser.add_argument('--step-timings', action='store_true')
    args = parser.parse_args(argv)
    if args.acceptance is not None and args.weights is None:
        parser.error('--acceptance 需要同时提供候选权重')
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
                from worldmodel.runtime.s5_release import (
                    M1_TERRAIN_FILE, accepted_weights, verify_loaded_weights, verify_m1_terrain,
                )

                expected = accepted_weights(args.acceptance) if args.acceptance is not None else None
                m1_terrain = None
                if args.m1_layout:
                    from worldmodel.ml.model_chunk_g import ChunkGenerator
                    from worldmodel.runtime.s3_playtest import CHECKPOINTS

                    path = (args.weights / M1_TERRAIN_FILE if expected is not None
                            else Path("assets/training/s2") / CHECKPOINTS["G"][1])
                    verify_m1_terrain(path)
                    m1_terrain = ChunkGenerator.load(path)
                service, trace = candidate_service(args.weights, m1_layout=args.m1_layout,
                                                   m1_terrain=m1_terrain,
                                                   lock_backends=expected is not None)
                if expected is not None:
                    try:
                        verify_loaded_weights(expected, trace.summary(sample_limit=0)['checkpoints'])
                    except ValueError:
                        service.close()
                        raise
        except (OSError, ValueError) as error:
            parser.error(str(error))
        try:
            serve(service, sys.stdin, output, measure_steps=args.step_timings, idle_replay=os.name == 'posix')
        finally:
            service.close()


if __name__ == '__main__':
    main()
