"""在短时预算内结算热点的离屏历史，并随存档保存已完成的进度。"""

from collections import deque
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
import json
from time import perf_counter_ns

from worldmodel.schema.ledger import WorldRecords
from worldmodel.schema.protocol import coordinate, world_from_dict, world_to_dict
from worldmodel.sim.timeskip_ref import (
    _ReplayBoundary, _crossings_by_tick, _merge_replay, _prepare_replay, _readonly_targets, _region,
    _run_replay_step,
)


_MAX_HOTSPOTS = 4
_STEP_BUDGET_NS = 1_850_000
_ACTIVE_AND_REPLAY_BUDGET_NS = 5_400_000


def _signature(targets, reads):
    digest = sha256()
    for kind, coord in sorted(reads):
        saved = targets.get(coord)
        digest.update(repr((kind, coord)).encode())
        if kind == 'water':
            chunk = saved.chunk if saved is not None else None
            if chunk is not None:
                digest.update(chunk.height.tobytes())
                digest.update(chunk.water_depth.tobytes())
        else:
            entities = saved.entities.values() if saved is not None else ()
            blockers = sorted((entity.id, entity.pos, entity.half, entity.static, entity.solid)
                              for entity in entities if entity.integrity > 0.)
            digest.update(repr(blockers).encode())
    return digest.hexdigest()


def _timeline_signature(timeline, tick):
    payload = [(step, [(asdict(event), at_start) for event, at_start in incoming])
               for step, incoming in sorted(timeline.items()) if step <= tick]
    return sha256(json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _action_signature(records, after, until):
    payload = [(tick, [asdict(action) for action in actions]) for tick, actions in sorted(records.actions_by_tick.items())
               if after < tick <= until]
    return sha256(json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


class _ReplayJob:
    def __init__(self, simulator, coord, *, archived=None):
        world, records = simulator.world, simulator.records
        self.saved = records.offscreen[coord]
        self.regions = {coord, *self.saved.neighbors}
        boundary = _readonly_targets(world, records, self.regions)
        self.boundary_reads = set()
        self.timeline = _crossings_by_tick(records, coord, self.regions, self.saved.tick, world.tick)
        self.crossing_state = self._crossing_state(records)
        self.delivered = {}
        if archived is None:
            self.world = _prepare_replay(world, records, coord, self.saved)
            self.records = WorldRecords()
        else:
            shadow = world_from_dict(archived['world'], generator=world.generator)
            self.boundary_reads = {(kind, coordinate(peer)) for kind, peer in archived['boundary_reads']}
            if (archived['unloaded_tick'] != self.saved.tick
                    or archived['boundary'] != _signature(boundary, self.boundary_reads)
                    or (shadow.key, shadow.day_ticks, shadow.flat_ground) != (world.key, world.day_ticks, world.flat_ground)
                    or not self.saved.tick < shadow.tick <= world.tick or shadow.chunks.keys() != self.regions):
                raise ValueError('离屏检查点与世界边界不符')
            if (archived['incoming'] != _timeline_signature(self.timeline, shadow.tick)
                    or archived['actions'] != _action_signature(records, self.saved.tick, shadow.tick)):
                raise ValueError('离屏检查点已被迟到流水影响')
            self.world = shadow
            self.records = WorldRecords.from_dict(archived['records'], shadow)
            if (self.records.offscreen or self.records.pending_arrivals or self.records.delivered_arrivals
                    or self.records.actions_by_tick or self.records.cultivation is not None):
                raise ValueError('无效的热点检查点记录')
            self.world.offscreen_coords = _ReplayBoundary(self.regions)
        self.world.sea_weather = world.sea_weather
        self.records.offscreen = deepcopy(boundary)
        self.origins = {identity: _region(entity.pos) for identity, entity in self.saved.entities.items()}
        for peer in self.saved.neighbors:
            self.origins.update({identity: _region(entity.pos)
                                 for identity, entity in records.replay_neighbors[self.saved.tick, peer].entities.items()})
        for tick, incoming in self.timeline.items():
            for event, _ in incoming:
                if event.to_region == coord and event.kind == 'entity':
                    self.origins[event.target] = event.from_region
                if tick <= self.world.tick and event.key in records.pending_arrivals and event.to_region == coord:
                    self.delivered[event.key] = tick

    def _crossing_state(self, records):
        return (tuple(len(records._crossings_by_region.get(coord, ())) for coord in sorted(self.regions)),
                tuple((key, tick) for key, tick in records.pending_arrivals.items() if key[3] in self.regions),
                tuple((key, tick) for key, tick in records.delivered_arrivals.items() if key[3] in self.regions))

    def refresh_timeline(self, simulator, coord):
        records = simulator.records
        state = self._crossing_state(records)
        if state == self.crossing_state:
            return True
        timeline = _crossings_by_tick(records, coord, self.regions, self.saved.tick, simulator.world.tick)
        if _timeline_signature(timeline, self.world.tick) != _timeline_signature(self.timeline, self.world.tick):
            return False
        self.timeline, self.crossing_state = timeline, state
        return True

    def advance(self, simulator, coord):
        records = simulator.records
        tick = self.world.tick + 1
        if records.offscreen.get(coord) is not self.saved:
            return False
        if not self.refresh_timeline(simulator, coord):
            return False

        def on_arrival(event):
            if event.to_region == coord:
                if event.kind == 'entity':
                    self.origins[event.target] = event.from_region
                if event.key in records.pending_arrivals:
                    self.delivered[event.key] = tick

        _run_replay_step(self.world, self.records, self.regions, simulator.run_tick,
                         records.actions_by_tick.get(tick, ()), self.timeline.get(tick, ()), on_arrival,
                         boundary_reads=self.boundary_reads)
        return True

    def valid(self, simulator, coord):
        world, records = simulator.world, simulator.records
        return (records.offscreen.get(coord) is self.saved and self.world.tick <= world.tick
                and self.refresh_timeline(simulator, coord)
                and _signature(self.records.offscreen, self.boundary_reads)
                == _signature(_readonly_targets(world, records, self.regions), self.boundary_reads))

    def archive(self, live_records):
        records = self.records.to_dict()
        records['offscreen'] = []
        return {'unloaded_tick': self.saved.tick, 'boundary': _signature(self.records.offscreen, self.boundary_reads),
                'boundary_reads': sorted(self.boundary_reads),
                'incoming': _timeline_signature(self.timeline, self.world.tick),
                'actions': _action_signature(live_records, self.saved.tick, self.world.tick),
                'world': world_to_dict(self.world), 'records': records}


class ReplayCheckpoints:
    def __init__(self):
        self.jobs = {}
        self.order = deque()

    def clear(self):
        self.jobs.clear()
        self.order.clear()

    def nominate(self, simulator, coord):
        saved = simulator.records.offscreen.get(coord)
        if (saved is not None and coord not in self.jobs and len(self.jobs) < _MAX_HOTSPOTS
                and (any(entity.burning or entity.char_level > 0. or entity.temp > 100.
                         for entity in saved.entities.values())
                     or (saved.chunk is not None and saved.chunk.smoke.any()))):
            self.jobs[coord] = _ReplayJob(simulator, coord)
            self.order.append(coord)

    def pump(self, simulator, started):
        deadline = min(perf_counter_ns() + _STEP_BUDGET_NS, started + _ACTIVE_AND_REPLAY_BUDGET_NS)
        self.advance_until(simulator, deadline)

    def advance_until(self, simulator, deadline, *, interrupted=None):
        clock = simulator.world.tick
        while self.order:
            progressed = False
            for _ in range(len(self.order)):
                if perf_counter_ns() >= deadline or (interrupted is not None and interrupted()):
                    return
                coord = self.order.popleft()
                job = self.jobs.get(coord)
                if job is None:
                    continue
                if job.world.tick < clock:
                    if not job.advance(simulator, coord):
                        del self.jobs[coord]
                        continue
                    progressed = True
                self.order.append(coord)
            if not progressed:
                return

    def restore(self, simulator, coord):
        job = self.discard(coord)
        if job is None:
            return False
        world, records = simulator.world, simulator.records
        # 通过流水与接缝校验的旧检查点也能承接余下步骤，避免重算已经确认的历史。
        if not job.valid(simulator, coord):
            return False
        while job.world.tick < world.tick:
            if not job.advance(simulator, coord):
                return False
        if not job.valid(simulator, coord):
            return False
        _merge_replay(world, records, coord, job.saved, job.world, job.records, job.origins, job.delivered)
        return True

    def discard(self, coord):
        job = self.jobs.pop(coord, None)
        if job is not None:
            self.order.remove(coord)
        return job

    def to_dict(self, simulator):
        return [[coord, job.archive(simulator.records)] for coord, job in self.jobs.items()
                if job.world.tick > job.saved.tick and job.valid(simulator, coord)]

    def load(self, simulator, archived):
        if not isinstance(archived, list) or len(archived) > _MAX_HOTSPOTS:
            return
        seen = set()
        for item in archived:
            try:
                key, payload = item
                coord = coordinate(key)
                if coord not in simulator.records.offscreen or coord in seen:
                    continue
                seen.add(coord)
                self.jobs[coord] = _ReplayJob(simulator, coord, archived=payload)
            except (KeyError, TypeError, ValueError):
                # 检查点是可丢弃的缓存，权威流水和原始离场快照仍可回访。
                continue
            self.order.append(coord)
