"""按粗窗口写回离屏远区冷松木的湿度。"""

from math import isfinite

from stage2.simulator import TICK_RATE, visible_entities

from .world_thermal import _dot, _limit, _wet_features


class DeferredPines:
    """记录原细步的天气增量，并在状态被读取前按发生顺序补齐。"""

    def __init__(self, interval=8):
        if type(interval) is not int or interval <= 0:
            raise ValueError("松木湿度的粗窗口须为正整数")
        self.interval = interval
        self._pending = {}
        self._thermal_bounds = None
        self._stays_cold = False
        self.deferred_ticks = 0
        self.deferred_updates = 0
        self.moisture_commits = 0

    @property
    def stats(self):
        return {"pine_coarse_interval_ticks": self.interval, "pine_deferred_ticks": self.deferred_ticks,
                "pine_deferred_updates": self.deferred_updates, "pine_moisture_commits": self.moisture_commits}

    def _cold_without_fire(self, weights):
        bounds = tuple(weights["heat"]), tuple(weights["ignition"])
        if bounds != self._thermal_bounds:
            heat, ignition = bounds
            # 湿度在 [0, 1] 内，零暴露散热和点燃两式的极值都在端点。
            self._stays_cold = (all(map(isfinite, (*heat, *ignition)))
                                and max(heat[2], heat[2] + heat[3]) <= 0
                                and min(ignition[0], ignition[0] + ignition[1]) > 0)
            self._thermal_bounds = bounds
        return self._stays_cold

    def _commit(self, world, entity_id):
        tree, deltas = self._pending.pop(entity_id)
        if world["entities"].get(entity_id) is tree:
            moisture = tree["moisture"]
            for delta in deltas:
                moisture = _limit(moisture + delta)
            tree.update(moisture=moisture, heat=0.0, fire_exposure=0)
            self.moisture_commits += 1

    def flush(self, world):
        """在动作读取状态或发布完整快照之前补齐所有松木。"""
        for entity_id in tuple(self._pending):
            self._commit(world, entity_id)

    def prepare(self, world, tick, weights, streams, *, visible_ids=None, moving_ids=()):
        """在天气及火流发布后返回本步可跳过完整热更新的松木编号。"""
        deferred = set()
        if streams or not self._cold_without_fire(weights):
            self.flush(world)
            return deferred

        if visible_ids is None:
            visible_ids = visible_entities(world)
        player_region = world["entities"]["han-li"]["region"]
        region_deltas = {}
        for entity_id, tree in world["entities"].items():
            if (tree["kind"] != "pine" or not tree["alive"] or tree["region"] == player_region
                    or entity_id in visible_ids or entity_id in moving_ids or any(tree.get("velocity", ()))
                    or tree["heat"] != 0 or tree["burning"] or tree.get("fire", 0) != 0
                    or tree.get("fire_exposure", 0) != 0):
                continue

            region = tree["region"]
            if region not in region_deltas:
                region_deltas[region] = (1 / TICK_RATE) * _dot(_wet_features(world["weather"][region]), weights["wet"])
            pending = self._pending.get(entity_id)
            if pending is None or pending[0] is not tree:
                pending = self._pending[entity_id] = (tree, [])
            pending[1].append(region_deltas[region])
            deferred.add(entity_id)

        for entity_id in self._pending.keys() - deferred:
            self._commit(world, entity_id)
        if deferred:
            self.deferred_ticks += 1
            self.deferred_updates += len(deferred)
        if tick % self.interval == 0:
            self.flush(world)
        return deferred
