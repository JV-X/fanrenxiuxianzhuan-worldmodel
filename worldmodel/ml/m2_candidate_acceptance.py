"""为同一组六簇候选权重采集十一项实际验收证据。"""

from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter_ns

from worldmodel.exams import grader, m2_grader
from worldmodel.exams.m2_cases import run_case
from worldmodel.ml.m2_backends import candidate_service
from worldmodel.ml.m2_candidate_trace import CandidateTrace
from worldmodel.ml.m2_dataset import PRODUCTION, _recipes, audit_m2_dataset
from worldmodel.ml.m2_experts import CLUSTERS
from worldmodel.ml.m2_wet_fire_acceptance import evaluate as wet_fire
from worldmodel.runtime.s5_release import ACCEPTANCE_CHECKS
from worldmodel.schema.units import TICK_RATE, chunk_at
from worldmodel.runtime.self_test import SEED


def _check(ok, **evidence):
    return {'status': 'passed' if ok else 'failed', **evidence}


def _dataset_manifest(dataset):
    path = Path(dataset)
    return (path / 'manifest.json' if path.is_dir() else path).read_bytes()


def _unchanged_training_clusters(previous, current):
    if previous['scope'] != PRODUCTION or previous['reference'] != current['reference']:
        return set()
    recipes = _recipes(current['schemas'], declared=current['schemas'])
    return {cluster for cluster, recipe in recipes.items()
            if previous['schemas'].get(cluster) == current['schemas'][cluster]
            and all(previous['sources'].get(path) == current['sources'][path] for path in recipe.sources)
            and [shard for shard in previous['shards'] if shard['cluster'] == cluster]
            == [shard for shard in current['shards'] if shard['cluster'] == cluster]}


def _data_evidence(directory, dataset, checksums, *, prior_dataset=None):
    audit = audit_m2_dataset(dataset, require_production=True)
    eligible, prior_checksum = set(), None
    if prior_dataset is not None:
        current = _dataset_manifest(dataset)
        if sha256(current).hexdigest() != audit['manifest_sha256']:
            raise ValueError('正式数据清单在核对旧版期间发生变化')
        prior = _dataset_manifest(prior_dataset)
        eligible = _unchanged_training_clusters(json.loads(prior), json.loads(current))
        prior_checksum = sha256(prior).hexdigest()
    reports = {}
    reused = []
    for cluster in CLUSTERS:
        report = json.loads((directory / f'{cluster}.report.json').read_bytes())
        trained_on = report['dataset_audit']['manifest_sha256']
        matches = trained_on == audit['manifest_sha256']
        if not matches and cluster in eligible and trained_on == prior_checksum:
            matches = True
            reused.append(cluster)
        if (report.get('status') != 'candidate_trained' or report.get('cluster') != cluster
                or not matches
                or report['artifacts']['weights-fp16.safetensors']['sha256'] != checksums[cluster]['sha256']):
            raise ValueError(f'{cluster} 权重与训练报告或通过审计的数据清单不一致')
        reports[cluster] = report['artifacts']['weights-fp16.safetensors']
    return _check(audit['seed_overlaps'] == audit['layout_family_overlaps']
                  == audit['reference_configuration_overlaps'] == 0, data=audit, bound_weights=reports,
                  reused_from_prior=reused, prior_manifest_sha256=prior_checksum)


class _CandidateEvidence:
    def __init__(self):
        self.routing = {}
        self.maximum_online = 0

    def collect(self, traces):
        for trace in traces:
            report = trace.summary(sample_limit=0)
            activation = report['step_activation']['max_online_active_parameters']
            self.maximum_online = max(self.maximum_online, activation or 0)
            for cluster, load in report['routes'].items():
                family_counts, expert_counts = self.routing.setdefault(cluster, (
                    [0] * len(load['family_counts']), [[0] * len(group) for group in load['expert_counts']],
                ))
                for index, family in enumerate(load['family_counts']):
                    family_counts[index] += family
                    for expert, count in enumerate(load['expert_counts'][index]):
                        expert_counts[index][expert] += count
        traces.clear()


def _grade_m1_candidate(service, trace):
    simulator = service._simulator
    # 旧卷保留原地形与水深，同时用实际 G 权重生成候选群系。
    generator = service._backend('G', 'm2-g').for_m2(seafloor=False, tick=lambda: 0)
    before = trace.summary(sample_limit=0)['routes'].get('G', {}).get('calls', 0)
    report = grader.grade_exam(set(range(1, 8)), stages=simulator.stages, time_skip=simulator.time_skip,
                               generator=generator)
    after = trace.summary(sample_limit=0)['routes'].get('G', {}).get('calls', 0)
    report['geography_candidate_calls'] = after - before
    return report


def grade_cluster_replacement(weights, manifest, *, progress=None):
    """测一次依次替换后的组合，读取同一冻结卷并记录每个权重的实际调用。"""
    order = tuple(cluster for cluster in CLUSTERS if cluster in weights)
    if not order or order != CLUSTERS[:len(order)] or len(order) != len(weights):
        raise ValueError('逐簇复验须按 G、A、B、C、D、T 顺序启用')
    exam = m2_grader.load_manifest(manifest)
    source = CandidateTrace(weights)
    traces = []
    evidence = _CandidateEvidence()

    def create():
        service, trace = candidate_service(source, allow_partial=True)
        traces.append(trace)
        return service

    service = create()
    try:
        service.handle({'op': 'start', 'ruleset': 'm2', 'seed': SEED, 'active_radius': 0,
                        'm2_world': {'geography': True}})
        service.handle({'op': 'step', 'ticks': TICK_RATE})
        m1 = _grade_m1_candidate(service, traces[-1])
    finally:
        service.close()
    del service
    if progress is not None:
        progress(f'M1 七组完成，{m1["passed_cases"]}/{m1["offline_cases"]} 题通过。开始 M2 参考与替换复验。')
    cases = [case['id'] for paper in exam['papers'] for case in paper['cases']]
    index = 0

    def create_m2():
        nonlocal index
        evidence.collect(traces)
        if progress is not None and (index == 0 or index % 20 == 0 or index == len(cases) - 1):
            progress(f'M2 替换复验 · 第 {index + 1}/{len(cases)} 题 {cases[index]}')
        index += 1
        return create()

    m2 = m2_grader.grade_exam(manifest_path=manifest, service_factory=create_m2)
    evidence.collect(traces)
    routes = evidence.routing
    alive = set(routes) == set(order) and all(min(families) > 0 and min(count for group in members for count in group) > 0
                                              for families, members in routes.values())
    passed = (alive and m1['geography_candidate_calls'] > 0 and m1['offline_status'] == m2['status'] == 'passed'
              and m1['critical_errors'] == m2['critical_errors'] == 0)
    return {'stage': 'S5-3', 'mode': 'cluster-replacement', 'status': 'passed' if passed else 'failed',
            'clusters': order, 'weights': source.summary(sample_limit=0)['checkpoints'],
            'routing': _check(alive, counts=routes), 'm1': m1, 'm2': m2}


def _conservation(factory):
    from worldmodel.exams.m2_cases_life import _creature

    seed = m2_grader.m2_seed_for('development', 100_153)
    home, away = [490., .875, 104.], [-170., .875, 104.]
    position, pond = [511.8, 1., 118.], [515., 1., 118.]
    source, destination = (chunk_at(point[0], point[2]) for point in (position, pond))
    identity = 'm2:s5-migrant'
    routes = {}
    for mode in ('present', 'away', 'split'):
        service = factory()
        try:
            service.handle({'op': 'start', 'ruleset': 'm2', 'seed': seed, 'flat_ground': 0.,
                            'position': home, 'active_radius': 1, 'm2_world': {'ecology': {
                                'creatures': [_creature('s5-migrant', position, thirst=.9, health=3., poison=1., speed=6)],
                                'resources': [{'id': 'm2:s5-pond', 'kind': 'water', 'position': pond}],
                            }}})
            service.handle({'op': 'step'})
            streamed = True
            if mode != 'present':
                snapshot = service.handle({'op': 'teleport', 'position': away, 'active_radius': 0})
                streamed = source not in snapshot['active_chunks'] and destination not in snapshot['active_chunks']
            for half in (1, 2):
                for _ in range(300 * TICK_RATE // 240):
                    snapshot = service.handle({'op': 'step', 'ticks': 240})
                if mode == 'split' and half == 1:
                    checkpoint = service.handle({'op': 'teleport', 'position': home, 'active_radius': 1})
                    returned = service.handle({'op': 'teleport', 'position': away, 'active_radius': 0})
                    streamed &= (source in checkpoint['active_chunks'] and source not in returned['active_chunks']
                                 and checkpoint['tick'] == returned['tick'] == 1 + 300 * TICK_RATE)
            if mode != 'present':
                snapshot = service.handle({'op': 'teleport', 'position': home, 'active_radius': 1})
            ledger = service._simulator.records.cultivation
            history = [(tick, event) for tick, event in ledger.to_data() if event['identity'] == identity]
            queried = [ledger.inspect(identity, step) for step in (0, 1, 2, snapshot['tick'])]
            routes[mode] = {'streamed': streamed, 'tick': snapshot['tick'], 'history': history, 'states': queried}
        finally:
            service.close()
    reference = routes['present']
    observed = [event['kind'] for _, event in reference['history']]
    return _check(observed == ['spawn_creature', 'move_creature', 'kill_creature']
                  and reference['states'][0] is None and reference['states'][-1]['alive'] is False
                  and reference['states'][-1]['region'] == destination
                  and all(route == reference for route in routes.values()), seed=seed, routes=routes)


def _cold_pond(case, factory):
    x, _, z = case['inputs']['start']['position']
    pond = chunk_at(x, z)
    returns = []

    def observe():
        service = factory()
        backends = service._backends['T']
        model = backends['m2-t']

        def timed(world, records, coord, run_tick):
            before = model.statistics['learned_ice_ticks']
            start = perf_counter_ns()
            result = model(world, records, coord, run_tick)
            if coord == pond and (learned := model.statistics['learned_ice_ticks'] - before) > 0:
                returns.append({'tick': world.tick, 'milliseconds': (perf_counter_ns() - start) / 1e6,
                                'learned_ice_ticks': learned})
            return result

        backends['m2-t'] = timed
        return service

    metrics = run_case(case, service_factory=observe)
    passed = (len(returns) == 3 and metrics['pond_streamed_full_600_seconds'] and metrics['pond_freezes_then_melts']
              and metrics['pond_away_ice_absolute_error_m'] <= .01 and metrics['pond_split_ice_absolute_error_m'] <= .01)
    return _check(passed, metrics=metrics, returns=returns)


def evaluate_candidate(directory, dataset, manifest, *, realtime=False, progress=None, prior_dataset=None):
    directory = Path(directory)
    exam_sources = m2_grader.load_manifest(manifest)
    cases = {case['id']: case for paper in exam_sources['papers'] for case in paper['cases']}
    checkpoint_paths = {cluster: directory / f'{cluster}.safetensors' for cluster in CLUSTERS}
    source = CandidateTrace(checkpoint_paths)
    traces = []
    evidence = _CandidateEvidence()

    def create():
        service, trace = candidate_service(source)
        traces.append(trace)
        return service

    service = create()
    try:
        checksums = traces[-1].summary(sample_limit=0)['checkpoints']
        data = _data_evidence(directory, dataset, checksums, prior_dataset=prior_dataset)
        if progress is not None:
            progress('六簇权重与正式制样核对完成，开始 M1 七组复验。')
        service.handle({'op': 'start', 'ruleset': 'm2', 'seed': SEED, 'active_radius': 1,
                        'm2_world': {'geography': True}})
        service.handle({'op': 'step', 'ticks': TICK_RATE})
        m1 = _grade_m1_candidate(service, traces[-1])
    finally:
        service.close()
    del service
    if progress is not None:
        progress(f'M1 七组完成，{m1["passed_cases"]}/{m1["offline_cases"]} 题通过。开始复验两套 M2 冻卷。')

    def create_exam_service():
        evidence.collect(traces)
        return create()

    m2 = m2_grader.grade_exam(manifest_path=manifest, service_factory=create_exam_service)
    evidence.collect(traces)
    if progress is not None:
        progress('两套 M2 冻卷复验结束，开始冷潭和多热点离屏测量。')
    cold = _cold_pond(cases['B-580'], create)
    evidence.collect(traces)

    def hot_progress(index, mode, route):
        evidence.collect(traces)
        if progress is not None:
            p99 = route['step_latency']['p99_ms']
            progress(f'热区种子 {index} 的 {mode} 路线完成，世界步 P99 为 {p99:.3f} 毫秒。')

    burn = wet_fire(service_factory=create, legacy_fallback=True, paced=realtime, progress=hot_progress)
    parameters = sum(weight['parameters'] for weight in checksums.values())
    size = sum(weight['bytes'] for weight in checksums.values())
    lifecycle = next(row for paper in m2['papers'] for row in paper['cases'] if row['id'] == 'A-159')
    custody = next(row for paper in m2['papers'] for row in paper['cases'] if row['id'] == 'A-04')
    if progress is not None:
        progress('热区测量完成，开始十分钟三路线身份与生死对照。')
    precise_lifecycle = _conservation(create)
    evidence.collect(traces)
    activation = evidence.maximum_online
    routing = evidence.routing
    executed = set(routing)
    results = {
        'candidate_binding': _check(executed == set(CLUSTERS), checksums=checksums, executed=sorted(executed)),
        'frozen_exams': _check(m1['geography_candidate_calls'] > 0 and m1['offline_status'] == m2['status'] == 'passed'
                               and m1['critical_errors'] == m2['critical_errors'] == 0, m1=m1, m2=m2),
        'data_isolation': data,
        'total_parameters': _check(22_000_000 <= parameters <= 25_000_000, actual=parameters),
        'weight_size': _check(45_000_000 <= size <= 100_000_000, bytes=size),
        'step_activation': _check(0 < activation <= 4_100_000, maximum=activation),
        'routing': _check(executed == set(CLUSTERS) and all(
            min(families) > 0 and min(count for group in experts for count in group) > 0
            for families, experts in routing.values()), routed_counts=routing),
        'main_loop_p99': _check(burn['gates']['main_loop_p99_under_8_ms']
                                and burn['gates'].get('paced_p99_start_lag_under_one_tick', not realtime),
                                realtime=realtime, timings=burn['latency']),
        'conservation': _check(lifecycle['passed'] and custody['passed'] and precise_lifecycle['status'] == 'passed',
                               migration=lifecycle, unique_item=custody, ten_minute=precise_lifecycle),
        'burn_return': _check(burn['passed'], evidence=burn),
        'cold_pond': cold,
    }
    if results.keys() != ACCEPTANCE_CHECKS:
        raise RuntimeError('候选报告与离线包的十一项验收口径不同')
    changed = [cluster for cluster, path in checkpoint_paths.items()
               if sha256(path.read_bytes()).hexdigest() != checksums[cluster]['sha256']]
    if changed:
        raise ValueError(f'候选验收期间权重发生变化：{", ".join(changed)}')
    return {'stage': 'S5-4', 'mode': 'candidate',
            'status': 'passed' if all(row['status'] == 'passed' for row in results.values()) else 'failed',
            'candidate': results}
