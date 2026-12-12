"""在玩家窗口切开水路时保持接缝同一步状态。"""

from collections import defaultdict

import numpy as np

from worldmodel.schema.units import chunk_at
from worldmodel.sim.stage_c_water import MIN_DEPTH


_EDGES = (
    ((-1, 0), (slice(None), 0)), ((1, 0), (slice(None), -1)),
    ((0, -1), (0, slice(None))), ((0, 1), (-1, slice(None))),
)


def _mobile(chunk, edge=np.s_[:, :]):
    return chunk is not None and np.any(chunk.water_depth[edge] - chunk.base_water_depth[edge] > MIN_DEPTH)


class StreamedWater:
    """让窗口外仍与玩家相邻的水路参与同一步结算。"""

    def __init__(self):
        self.visible = None
        self.links = set()

    def set_window(self, world, visible, newly_loaded=()):
        candidates = set(newly_loaded) - visible
        if self.visible != visible:
            candidates.update(world.chunks.keys() - visible)
        for x, z in candidates:
            chunk = world.chunks.get((x, z))
            for (dx, dz), _ in _EDGES:
                peer = x + dx, z + dz
                target = world.chunks.get(peer)
                if target is not None and (_mobile(chunk) or _mobile(target)):
                    self.links.add(frozenset(((x, z), peer)))
        self.visible = visible
        return self.resident(world)

    def resident(self, world):
        if self.visible is None:
            return set()
        attached = defaultdict(set)
        self.links = {link for link in self.links if link <= world.chunks.keys()
                      and any(_mobile(world.chunks[coord]) for coord in link)}
        for link in self.links:
            left, right = link
            attached[left].add(right)
            attached[right].add(left)
        resident = set(self.visible)
        pending = list(self.visible)
        while pending:
            peers = attached.get(pending.pop(), set()) - resident
            resident.update(peers)
            pending.extend(peers)
        self.links = {link for link in self.links if link <= resident}
        return resident

    def prepare(self, simulator, actions):
        if self.visible is None:
            return
        world, offline = simulator.world, simulator.records.offscreen
        water = set()
        for action in actions:
            if action.kind != "water" or action.amount <= 0.:
                continue
            position = action.position
            if position is None:
                target = world.entities.get(action.target)
                if target is None and action.target:
                    target = next((saved.entities[action.target] for saved in offline.values()
                                   if action.target in saved.entities), None)
                if target is not None:
                    position = target.pos
            if position is not None:
                water.add(chunk_at(position[0], position[2]))
        # 向窗口外水槽倒水时，共用活动供水区的水口需要在第一笔转移前一起接回。
        # 若等某一侧已经过水才接另一侧，另一侧的影子会读取不同的接缝状态。
        shared_donors = {(x + dx, z + dz) for x, z in water if (x, z) in offline or (x, z) not in self.visible
                         for (dx, dz), _ in _EDGES if (x + dx, z + dz) in self.visible}
        for x, z in tuple(world.chunks):
            coord = x, z
            source = world.chunks[coord]
            for (dx, dz), edge in _EDGES:
                peer = x + dx, z + dz
                if peer not in offline and (peer in self.visible or coord not in self.visible):
                    continue
                saved = offline.get(peer)
                if saved is not None:
                    target = saved.chunk
                else:
                    target = world.chunks.get(peer)
                opposite = tuple(-1 - part if isinstance(part, int) else part for part in edge)
                target_wet = _mobile(target) if saved is not None else _mobile(target, opposite)
                if coord in water or coord in shared_donors or peer in water or _mobile(source, edge) or target_wet:
                    if saved is not None:
                        simulator.restore(peer)
                    if peer in world.chunks:
                        self.links.add(frozenset((coord, peer)))
