"""将候选权重绑定到世界的正常阶段和领域组件。"""

from pathlib import Path

from worldmodel.ml.m2_candidate_trace import CandidateTrace
from worldmodel.ml.m2_experts import CLUSTERS
from worldmodel.runtime.service import SimulationService
from worldmodel.sim.stage_d_records import step as record_step


def _ecology_stage(candidate):
    def stage(world, context):
        record_step(world, context)

    stage.ecology_candidate = candidate
    return stage


def candidate_service(weights, *, allow_partial=False, m1_layout=False, m1_terrain=None, lock_backends=False):
    if isinstance(weights, CandidateTrace):
        trace = weights.fork()
        clusters = set(trace.summary(sample_limit=0)['checkpoints'])
    else:
        if isinstance(weights, (str, Path)):
            root = Path(weights)
            weights = {cluster: root / f'{cluster}.safetensors' for cluster in CLUSTERS}
        missing = [cluster for cluster, path in weights.items() if not Path(path).is_file()]
        if missing:
            raise ValueError(f'M2 缺少权重文件：{", ".join(missing)}')
        trace = CandidateTrace(weights)
        clusters = set(weights)
    if not clusters or clusters - set(CLUSTERS) or (not allow_partial and clusters != set(CLUSTERS)):
        raise ValueError('M2 终版加载需要 G/A/B/C/D/T 六份权重')
    trace.check_online_budget()

    from worldmodel.ml.m2_ecology_release import ReleaseEcology
    from worldmodel.ml.m2_environment_release import ReleaseEnvironment
    from worldmodel.ml.m2_geography_candidate import GeographyCandidate
    from worldmodel.ml.m2_matter_release import ReleaseMatter
    from worldmodel.ml.m2_physics_release import ReleasePhysics
    from worldmodel.ml.m2_timeskip_candidate import TimeskipCandidate

    adapters = dict(G=GeographyCandidate, A=ReleaseEnvironment, B=ReleasePhysics, C=ReleaseMatter,
                    D=lambda reader: _ecology_stage(ReleaseEcology(reader)), T=TimeskipCandidate)
    operators = {cluster: {f'm2-{cluster.lower()}': adapters[cluster](trace)}
                 for cluster in CLUSTERS if cluster in clusters}
    defaults = {cluster: next(iter(choices)) for cluster, choices in operators.items()}
    from worldmodel.runtime.s3_layout import decorate

    def decorate_m1(generator):
        if m1_terrain is not None and isinstance(generator, GeographyCandidate):
            # 第八组的碰撞地形沿用当时的地图。新 G 负责同一区块的群系。
            return generator.for_m2(seafloor=False, tick=lambda: 0, generate=decorate(m1_terrain))
        return decorate(generator)

    return SimulationService(backends=operators, default_backends=defaults,
                             decorate_generators=decorate_m1 if m1_layout else None, candidate_trace=trace,
                             lock_backends=lock_backends), trace
