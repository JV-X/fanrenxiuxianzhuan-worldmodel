"""S6 地标碰撞。与 Unity 共用入口锚点，按水平网格筛选三角面。"""

from collections import defaultdict
from heapq import heappop, heappush
from math import floor, hypot
from pathlib import Path
from struct import unpack

import numpy as np

from worldmodel.chunks.m2_geography import LANDMARKS
from worldmodel.schema.units import chunk_at

CELL = 4
BODY = (.32, .875, .32)


def _triangles(path):
    with Path(path).open('rb') as file:
        if file.read(4) != b'\x01\x00\x36\x53':
            raise ValueError('地标碰撞版本不符')
        while header := file.read(4):
            name = file.read(unpack('<i', header)[0]).decode()
            ax, az, count = unpack('<ffi', file.read(12))
            data = np.frombuffer(file.read(count * 12), '<f4').reshape(-1, 3, 3)
            site = LANDMARKS[name]
            x, z = site.entrance_xz
            dx, dz = site.center_xz[0] - x, site.center_xz[1] - z
            length = hypot(ax, az) * hypot(dx, dz)
            c, s = ((-ax*dx - az*dz) / length, (az*dx - ax*dz) / length) if length else (1., 0.)
            yield name, data @ np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]]) + (x, 0., z)


def _sweep(triangles, start, end, half):
    """连续分离轴测试，返回身体沿线段首次接触的比例。"""
    if not len(triangles):
        return 1.
    edges = np.roll(triangles, 1, axis=1) - triangles
    basis = np.broadcast_to(np.eye(3), edges.shape)
    axes = np.concatenate((basis, np.cross(edges[:, :1], edges[:, 1:2]),
                           np.cross(edges[:, :, None], np.eye(3)).reshape(-1, 9, 3)), axis=1)
    projections = np.einsum('nvi,nki->nkv', triangles - start, axes)
    radius = np.abs(axes) @ half
    low = projections.min(axis=2) - radius
    high = projections.max(axis=2) + radius
    speed = axes @ (np.asarray(end) - start)
    fixed = np.abs(speed) < 1e-10
    possible = ~np.any(fixed & ((low > 0) | (high < 0)), axis=1)
    speed[fixed] = 1.
    a, b = low / speed, high / speed
    enter = np.where(fixed, -np.inf, np.minimum(a, b)).max(axis=1)
    leave = np.where(fixed, np.inf, np.maximum(a, b)).min(axis=1)
    valid = possible & (leave >= np.maximum(enter, 0.)) & (leave > 0.)
    if not np.array_equal(start, end):
        # 旧档或插值误差造成的初始重叠允许脱离。
        valid &= enter >= -1e-7
    return max(0., float(enter[valid].min(initial=1.)))


class LandmarkCollision:
    def __init__(self, world, path):
        self.world = world
        self.routes = {}
        self.cells = defaultdict(list)
        self.ground = {}
        self.heights = {}
        for name, triangles in _triangles(path):
            # 低台阶由地形运动处理，避免把地面本身当成立墙。
            lo = np.floor(triangles.min(axis=1)[:, ::2] / CELL).astype(int)
            hi = np.floor(triangles.max(axis=1)[:, ::2] / CELL).astype(int)
            width = hi - lo + 1
            sizes = width.prod(axis=1)
            index = np.repeat(np.arange(len(lo)), sizes)
            offset = np.arange(len(index)) - np.repeat(np.cumsum(sizes) - sizes, sizes)
            x = lo[index, 0] + offset % width[index, 0]
            z = lo[index, 1] + offset // width[index, 0]
            keys = x * 1000000 + z
            order = keys.argsort()
            for group in np.split(order, np.flatnonzero(np.diff(keys[order])) + 1):
                if len(group):
                    i = group[0]
                    faces = triangles[index[group]]
                    self.cells[int(x[i]), int(z[i])].append((name, faces, faces.min(1), faces.max(1)))

    def height(self, x, z):
        coord = chunk_at(x, z)
        chunk = self.world.chunks.get(coord) or self.world.passive_chunks.get(coord)
        if chunk is None:
            if coord not in self.heights:
                self.heights[coord] = self.world.make_chunk(coord)
            chunk = self.heights[coord]
        return chunk.ground(x, z)[0]

    def sweep(self, start, end, half=BODY):
        x, y, z = start
        u, v, w = end
        a, b, c = half
        step = min(.24, b * .4)
        fraction = 1.
        for col in range(floor((min(x,u)-a)/CELL), floor((max(x,u)+a)/CELL)+1):
            for row in range(floor((min(z,w)-c)/CELL), floor((max(z,w)+c)/CELL)+1):
                for name, faces, minimum, maximum in self.cells.get((col, row), ()):
                    if name not in self.ground:
                        self.ground[name] = self.height(*LANDMARKS[name].entrance_xz)
                    h = self.ground[name] - step / 2
                    low = (min(x,u)-a, min(y,v)-h-b+step/2, min(z,w)-c)
                    high = (max(x,u)+a, max(y,v)-h+b-step/2, max(z,w)+c)
                    mask = ((maximum >= low) & (minimum <= high)).all(axis=1)
                    if mask.any():
                        fraction = min(fraction, _sweep(faces[mask], (x,y-h,z), (u,v-h,w), (a,b-step/2,c)))
        return fraction

    def nearest(self, position, half=BODY):
        if self.sweep(position, position, half) == 1:
            return position
        x, _, z = position
        for ring in range(1, 17):
            for i in range(-ring, ring+1):
                for j in range(-ring, ring+1):
                    if max(abs(i), abs(j)) != ring:
                        continue
                    u, w = x+i*.5, z+j*.5
                    if chunk_at(u,w) != chunk_at(x,z):
                        continue
                    p = (u, self.height(u,w)+half[1], w)
                    if self.sweep(p, p, half) == 1:
                        return p
        return position

    def steer(self, actor, direction, travel, space):
        x,y,z = actor.position
        dx,_,dz = direction
        length = hypot(dx,dz)
        if length < 1e-8:
            return actor.position
        dx, dz = dx/length, dz/length
        def point(u, w):
            scene = space.geometry(actor.position, (u, y, w))
            key = chunk_at(u, w)
            chunk = scene.chunks.get(key) or scene.passive_chunks[key]
            h, normal = chunk.ground(u, w)
            return (u, h+.875, w) if normal[1] >= .57 else None

        def clear(a, b):
            return (b is not None and abs(b[1]-a[1]) <= max(.24, hypot(b[0]-a[0], b[2]-a[2])*1.45)
                    and self.sweep(a, b) == 1 and not space.blocked(a, b, ignore=(actor.id,))
                    and space.transmission(a, b, 'physical') > 0.)

        target = actor.intent.position
        goal, route, retry = self.routes.get(actor.id, (None, [], 0))
        if goal != target:
            route, retry = [], 0
        while route and hypot(route[-1][0]-x, route[-1][2]-z) < .01:
            route.pop()
        if not route:
            step = point(x + dx*travel, z + dz*travel)
            if clear(actor.position, step):
                return step
            # 封路后每步仍检查前方，避免对未改变的目标每帧重搜整条绕行路线。
            if retry and self.world.tick < retry:
                return actor.position
            # 局部 A* 仅在受阻后运行。限定搜索半径与访问量，封闭目标交回行为层。
            origin = actor.position
            initial_distance = hypot(target[0]-x, target[2]-z)
            queue = [(0., 0., 0, 0)]
            costs = {(0, 0): 0.}
            parents = {}
            nodes = {(0, 0): origin}
            while queue and len(nodes) < 128:
                _, cost, i, j = heappop(queue)
                if cost > costs[i, j]:
                    continue
                here = nodes[i, j]
                distance = hypot(target[0]-here[0], target[2]-here[2])
                ahead = min(1., 4./max(.001, distance))
                probe = point(here[0]+(target[0]-here[0])*ahead, here[2]+(target[2]-here[2])*ahead)
                if cost and distance*(1.-ahead) < initial_distance and clear(here, probe):
                    route.append(probe)
                    while (i, j) in parents:
                        route.append(nodes[i, j])
                        i, j = parents[i, j]
                    break
                for di, dj in ((1,0),(-1,0),(0,1),(0,-1)):
                    key = i+di, j+dj
                    if costs.get(key, 1e9) <= cost+.65:
                        continue
                    u, w = x+key[0]*.65, z+key[1]*.65
                    nxt = point(u, w)
                    if not clear(here, nxt):
                        continue
                    nodes[key] = nxt
                    costs[key] = cost+.65
                    parents[key] = i, j
                    heappush(queue, (cost+.65+hypot(target[0]-u, target[2]-w), cost+.65, *key))
            self.routes[actor.id] = target, route, 0 if route else self.world.tick + 12
        if route:
            u, _, w = route[-1]
            amount = min(1., travel/max(.001,hypot(u-x, w-z)))
            step = point(x+(u-x)*amount, z+(w-z)*amount)
            if clear(actor.position, step):
                return step
            route.clear()
        return actor.position
