"""由实际候选推理收集权重身份、两级路由和逐步参数并集。"""

from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from weakref import WeakKeyDictionary

import numpy as np

from worldmodel.ml.m2_experts import CLUSTERS, ONLINE_CLUSTERS, ONLINE_PARAMETER_LIMIT, M2Predictor, RouteTrace


@dataclass(frozen=True)
class _Checkpoint:
    predictor: M2Predictor
    checksum: str
    size: int

    @classmethod
    def load(cls, cluster, path):
        data = Path(path).read_bytes()
        # 载入自有快照，避免原路径在读取权重和计算校验时指向不同版本。
        with TemporaryDirectory(prefix="m2-candidate-") as directory:
            snapshot = Path(directory) / "weights.safetensors"
            snapshot.write_bytes(data)
            predictor = M2Predictor.load(snapshot)
        if predictor.config.cluster != cluster:
            raise ValueError(f"权重属于 {predictor.config.cluster} 簇，不能用于 {cluster} 簇")
        return cls(predictor, sha256(data).hexdigest(), len(data))


@dataclass
class _Load:
    calls: int
    rows: int
    family_counts: np.ndarray
    expert_counts: np.ndarray

    @classmethod
    def empty(cls, config):
        return cls(0, 0, np.zeros(config.families, dtype=np.int64),
                   np.zeros((config.families, config.experts_per_family), dtype=np.int64))

    def add(self, stats):
        self.calls += 1
        self.rows += stats.rows
        self.family_counts += stats.family_counts
        self.expert_counts += stats.expert_counts

    def summary(self):
        return {"calls": self.calls, "rows": self.rows, "family_counts": self.family_counts.tolist(),
                "expert_counts": self.expert_counts.tolist()}


@dataclass
class _Usage:
    families: np.ndarray
    experts: np.ndarray
    fixed_route: RouteTrace | None = None

    def include(self, usage):
        self.families |= usage.families
        self.experts |= usage.experts

    def parameters(self, config):
        return int(config.parameters_for_routes(np.count_nonzero(self.families), np.count_nonzero(self.experts)))


class CandidateTrace:
    """同一记录中的相同世界步共享参数并集。独立观测时各自建一个记录。"""

    def __init__(self, checkpoints):
        if set(checkpoints) - set(CLUSTERS):
            raise ValueError("M2 候选权重只接受 G/A/B/C/D/T 簇")
        self._checkpoints = {cluster: _Checkpoint.load(cluster, checkpoints[cluster])
                             for cluster in CLUSTERS if cluster in checkpoints}
        self._initialize_counts()

    def check_online_budget(self):
        total = sum(source.predictor.config.maximum_step_parameters
                    for cluster, source in self._checkpoints.items() if cluster in ONLINE_CLUSTERS)
        if total > ONLINE_PARAMETER_LIMIT:
            raise ValueError(f"M2 在线权重无法保证每步激活上限：{total:,} > {ONLINE_PARAMETER_LIMIT:,}")

    def _initialize_counts(self):
        self._loads = {cluster: _Load.empty(source.predictor.config) for cluster, source in self._checkpoints.items()}
        self._ticks: dict[tuple[int, int], dict[str, _Usage]] = {}
        self._world = 0
        self._world_count = 0
        self._direct_worlds = WeakKeyDictionary()
        self._direct_timeline = ContextVar('m2_candidate_direct_timeline', default=None)
        self._execution_tick = ContextVar('m2_candidate_execution_tick', default=None)
        self._lock = Lock()
        self._routing_lock = Lock()

    def fork(self):
        """保留同一份已加载权重，独立记录另一条路线的世界步。"""
        other = object.__new__(type(self))
        other._checkpoints = self._checkpoints
        other._initialize_counts()
        return other

    def begin_world(self):
        with self._lock:
            self._world_count += 1
            self._world = self._world_count
        self._direct_timeline.set(None)

    def begin_implicit_world(self, world):
        """直跑考题复用阶段对象时，按各自世界实例登记独立时间线。"""
        if self._execution_tick.get() is not None:
            return
        with self._lock:
            timeline = self._direct_worlds.get(world)
            if timeline is None:
                self._world_count += 1
                timeline = self._direct_worlds[world] = self._world_count
        self._direct_timeline.set(timeline)

    @contextmanager
    def in_world_step(self, tick):
        token = self._execution_tick.set(tick)
        try:
            yield
        finally:
            self._execution_tick.reset(token)

    def predict(self, cluster, features, *, tick):
        """调用加载的权重，并返回模型输出供适配器直接使用。"""
        if type(tick) is not int or tick < 0:
            raise ValueError("M2 候选调用步号须为非负整数")
        if cluster not in self._checkpoints:
            raise ValueError(f"没有已加载的 {cluster} 簇候选权重")
        executing = self._execution_tick.get()
        direct = self._direct_timeline.get() if cluster in ONLINE_CLUSTERS and executing is None else None
        key = (self._world if direct is None else direct, tick if executing is None else executing)
        predictor = self._checkpoints[cluster].predictor
        shared = predictor.config.step_shared_routes
        with self._routing_lock if shared else nullcontext():
            selection = None
            if shared:
                with self._lock:
                    previous = self._ticks.get(key, {}).get(cluster)
                if previous is not None:
                    selection = previous.fixed_route
            values, routes = predictor.predict_with_routes(features, route_anchors=0 if shared else None,
                                                           fixed_route=selection)
            stats = routes.statistics(predictor.config)
            if stats.rows:
                if shared and selection is None:
                    selection = RouteTrace(routes.families[:1].copy(), routes.experts[:1].copy())
                usage = _Usage(stats.family_counts > 0, stats.expert_counts > 0, selection)
                with self._lock:
                    self._loads[cluster].add(stats)
                    uses = self._ticks.setdefault(key, {})
                    if cluster in uses:
                        uses[cluster].include(usage)
                    else:
                        uses[cluster] = usage
        return values

    def summary(self, *, sample_limit=20):
        """最大值遍历所有已观测步，样例按激活参数从高到低返回。"""
        if type(sample_limit) is not int or sample_limit < 0:
            raise ValueError("M2 候选报告的样例数量须为非负整数")
        with self._lock:
            checkpoints = {
                cluster: {
                    "sha256": source.checksum, "bytes": source.size,
                    "parameters": source.predictor.config.parameters, "config": asdict(source.predictor.config),
                }
                for cluster, source in self._checkpoints.items()
            }
            routes = {cluster: load.summary() for cluster, load in self._loads.items() if load.calls}
            steps = []
            for (world, tick), uses in self._ticks.items():
                counts = {cluster: uses[cluster].parameters(self._checkpoints[cluster].predictor.config)
                          for cluster in self._checkpoints if cluster in uses}
                step = {
                    "tick": tick, "by_cluster": counts,
                    "active_parameters": sum(counts.values()),
                    "online_active_parameters": sum(counts.get(cluster, 0) for cluster in ONLINE_CLUSTERS),
                }
                if world:
                    step['timeline'] = world
                steps.append(step)
        steps.sort(key=lambda step: (-step["active_parameters"], step.get('timeline', 0), step["tick"]))
        return {
            "scope": "observed_candidate_calls",
            "checkpoints": checkpoints,
            "executed_clusters": list(routes),
            "routes": routes,
            "step_activation": {
                "ticks_observed": len(steps),
                "max_active_parameters": steps[0]["active_parameters"] if steps else None,
                "max_online_active_parameters": max((step["online_active_parameters"] for step in steps), default=None),
                "samples": steps[:sample_limit],
            },
        }

    def to_json(self, *, sample_limit=20):
        return json.dumps(self.summary(sample_limit=sample_limit), ensure_ascii=False, allow_nan=False)
