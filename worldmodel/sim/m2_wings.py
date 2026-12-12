"""风雷翅冲刺的连续空间检查。"""

from math import ceil, floor
from types import SimpleNamespace

from worldmodel.schema.units import DT, SURFACE_CELL_M, chunk_at
from worldmodel.sim.geometry import EPSILON, _grid_crossings, add, box_contact, scale, terrain_fraction


BURST_DISTANCE = 12. * DT
BURST_COOLDOWN_TICKS = 24
_STOP_GAP = 1e-5


def _footprint_samples(origin, radius, motion, begin, end):
    lower, upper = origin - radius, origin + radius
    midpoint = motion * (begin + end) * .5
    first = floor((lower + midpoint) / SURFACE_CELL_M) + 1
    last = ceil((upper + midpoint) / SURFACE_CELL_M)
    edges = [(edge + motion * begin, edge + motion * end) for edge in (lower, upper)]
    return edges + [(line * SURFACE_CELL_M,) * 2 for line in range(first, last)]


def _terrain_contact(terrain, entity, delta):
    """在每个时段扫脚底与格网交集的角点，覆盖格线上的地形峰值。"""
    x, y, z = entity.pos
    hx, hy, hz = entity.half
    dx, dy, dz = delta
    bounds = sorted({
        0., 1.,
        *_grid_crossings(x - hx, dx, 0., 1.), *_grid_crossings(x + hx, dx, 0., 1.),
        *_grid_crossings(z - hz, dz, 0., 1.), *_grid_crossings(z + hz, dz, 0., 1.),
    })
    for begin, end in zip(bounds, bounds[1:]):
        xs = _footprint_samples(x, hx, dx, begin, end)
        zs = _footprint_samples(z, hz, dz, begin, end)
        y0, y1 = y - hy + dy * begin, y - hy + dy * end
        hit = min((
            fraction for x0, x1 in xs for z0, z1 in zs
            if (fraction := terrain_fraction(terrain, (x0, y0, z0), (x1, y1, z1))) is not None
        ), default=None)
        if hit is not None:
            return begin + hit * (end - begin)
    return None


def _swept_regions(members, delta):
    regions = set()
    for member in members:
        x, _, z = member.pos
        hx, _, hz = member.half
        dx, _, dz = delta
        west, south = chunk_at(x - hx + min(0., dx), z - hz + min(0., dz))
        east, north = chunk_at(x + hx + max(0., dx), z + hz + max(0., dz))
        for cx in range(west, east + 1):
            for cz in range(south, north + 1):
                regions.add((cx, cz))
    return regions


def _scene(world, members, delta, landing_entities):
    chunks, peers = {}, world.entities.copy()
    for region in sorted(_swept_regions(members, delta)):
        active = world.chunks.get(region)
        if active is not None:
            chunks[region] = active
            continue
        chunk = world.passive_chunks.get(region)
        if chunk is None and world.passive_snapshot is not None:
            chunk = world.passive_snapshot(region)
        chunks[region] = chunk = chunk or world.make_chunk(region)
        if landing_entities is not None and region in world.offscreen_coords:
            entities = landing_entities(world, region)
        else:
            entities = (world._initial_entity(obj) for obj in chunk.initial_objects)
        for entity in entities:
            peers.setdefault(entity.id, entity)
    return SimpleNamespace(chunks=chunks, passive_chunks={}), peers


def burst_path(world, actor, wings, family, delta, formations, landing_entities):
    exposed = {actor.id}
    for entity in family.values():
        if entity.container_id is None and entity.attached_to in exposed:
            exposed.add(entity.id)
    members = [
        entity for identity, entity in family.items()
        if identity in exposed and entity.integrity > 0. and (entity.solid or entity is actor or entity is wings)
    ]
    terrain, peers = _scene(world, members, delta, landing_entities)
    obstacles = [
        (peer.id, peer.pos, peer.half) for peer in peers.values()
        if peer.id not in family and peer.solid and peer.integrity > 0.
        and peer.attached_to is None and peer.container_id is None
    ]
    obstacles.extend(
        (identity, row["position"], row["half"]) for identity, row in formations.items()
        if row["active"] and row["channels"]["physical"] >= 1.
    )
    first = (float("inf"), "")
    for body in members:
        ground = _terrain_contact(terrain, body, delta)
        if ground is not None and (ground, "terrain") < first:
            first = ground, "terrain"
        for identity, center, half in obstacles:
            hit = box_contact(body.pos, delta, center, add(body.half, half), sweep=True)
            if hit is not None and (hit.fraction, identity) < first:
                first = hit.fraction, identity
    fraction, blocker = first
    if not blocker:
        return BURST_DISTANCE, None
    travel = max(0., BURST_DISTANCE * fraction - _STOP_GAP)
    return (travel if travel > EPSILON else 0.), blocker
