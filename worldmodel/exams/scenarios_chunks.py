from math import hypot, sqrt
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from worldmodel.chunks.manager import ChunkManager, measure_chunk_p99
from worldmodel.schema.protocol import Action
from worldmodel.schema.units import CHUNK_SIZE_M, DT, SURFACE_CELL_M, SURFACE_CELLS, chunk_at
from worldmodel.schema.world_state import Entity, WorldKey
from worldmodel.exams.scenarios_backend import create_simulator, create_world, generator_options


def _same_terrain(a, b) -> bool:
    arrays = ('height', 'water_depth', 'water_flow', 'biome_weights')
    geometry = ('coord', 'river_centerline', 'road_centerline', 'objects')
    return (
        all(np.array_equal(getattr(a, name), getattr(b, name)) for name in arrays)
        and all(getattr(a, name) == getattr(b, name) for name in geometry)
    )


def _sample_river_edge(chunk, z, *, east):
    # 从候选实际生成的两列格心值外推至分界线。分别从两岸采样，
    # 避免在同一张混合边界上查询两次掩盖某一岸缺水的问题。
    near, far = (-1, -2) if east else (0, 1)
    z_centers = chunk.coord[1] * CHUNK_SIZE_M + (np.arange(SURFACE_CELLS) + .5) * SURFACE_CELL_M

    def sample(field):
        edge = 1.5 * field[:, near] - .5 * field[:, far]
        return float(np.interp(z, z_centers, edge))

    depth = sample(chunk.water_depth)
    flow = tuple(sample(chunk.water_flow[..., axis]) for axis in range(2))
    return depth, flow


def river_road_reentry(seed, inputs):
    key = WorldKey(seed)
    target_x = inputs['target_x']
    height_error = edge_error = depth_error = flow_error = 0.0
    river_connected = road_connected = False
    reload_exact = True
    for row in inputs['route_rows']:
        coord = target_x, row
        target = ((target_x + .5) * CHUNK_SIZE_M, 75., (row + .5) * CHUNK_SIZE_M)
        delta = inputs['entry_chunk_distance'] * CHUNK_SIZE_M
        west_entry = (target[0] - delta, target[1], target[2])
        east_entry = (target[0] + delta, target[1], target[2])
        with ChunkManager(key, **generator_options()) as west, ChunkManager(key, **generator_options()) as east:
            west.visit(west_entry)
            east.visit(east_entry)
            from_west, from_east = west.visit(target), east.visit(target)
            height_error = max(height_error, float(np.max(np.abs(from_west.height - from_east.height))))
            entrances_equal = _same_terrain(from_west, from_east)
            adjacent = west.visit((target[0] + CHUNK_SIZE_M, target[1], target[2]))
            edge_error = max(edge_error, float(np.max(np.abs(from_west.height[:, -1] - adjacent.height[:, 0]))))
            if from_west.river_centerline and adjacent.river_centerline:
                x, z = from_west.river_centerline[-1]
                depth_a, flow_a = _sample_river_edge(from_west, z, east=True)
                depth_b, flow_b = _sample_river_edge(adjacent, z, east=False)
                flow_error = max(flow_error, hypot(flow_a[0] - flow_b[0], flow_a[1] - flow_b[1]))
                depth_error = max(depth_error, abs(depth_a - depth_b))
                river_connected |= entrances_equal and (x, z) == adjacent.river_centerline[0] and min(depth_a, depth_b) > 0
            if from_west.road_centerline and adjacent.road_centerline:
                road_connected |= entrances_equal and from_west.road_centerline[-1] == adjacent.road_centerline[0]
            west.unload(coord)
            unloaded = west.get_loaded(coord) is None
            with TemporaryDirectory() as directory:
                path = Path(directory) / 'map.json'
                west.save(path)
                with ChunkManager.load(path, **generator_options()) as reopened:
                    reload_exact &= unloaded and _same_terrain(from_west, reopened.visit(target))
    return {
        'direction_height_error_m': height_error,
        'shared_edge_error_m': edge_error,
        'river_connected': river_connected,
        'river_depth_error_m': depth_error,
        'river_flow_error_m_s': flow_error,
        'road_connected': road_connected,
        'reload_exact': reload_exact,
    }


def sword_roundtrip(seed, inputs):
    key = WorldKey(seed)
    x, y, z = inputs['start']
    start_coord = chunk_at(x, z)
    speed = inputs['speed']
    sampled_coords = ((start_coord[0] + i, start_coord[1]) for i in range(inputs['p99_trials']))
    p99 = measure_chunk_p99(key, sampled_coords, **generator_options())
    world = create_world(key)
    sim = create_simulator(world)
    half = inputs['sword_half_height']
    actor = Entity('rider', 'flesh', (x, y, z), half=(half, half, half), mass=75, kind='player', stance='flying')
    forward = Action('waypoint', actor.id, vector=(1., 0., 0.), amount=speed)
    down = inputs['reverse_downward_speed']
    reverse_x = sqrt(speed * speed - down * down)
    reverse = Action('waypoint', actor.id, vector=(-reverse_x, -down, 0.), amount=speed)
    unready = penetrations = 0
    speed_error = 0.0
    landed = False
    passed_coords = {start_coord}
    with ChunkManager(key, p99_seconds=p99, **generator_options()) as manager:
        world.chunk(start_coord, terrain=manager.visit(actor.pos))
        world.add(actor)
        manager.wait_for_preload(timeout=inputs['preload_timeout_s'])
        # Tick-driven simulation advances without pausing for a chunk load along the route.
        straight_limit = int((inputs['new_chunks'] + 1) * CHUNK_SIZE_M / (speed * DT))
        for _ in range(straight_limit):
            old_x, _, old_z = actor.pos
            if len(passed_coords) > inputs['new_chunks']:
                break
            ahead = chunk_at(old_x + speed * DT, old_z)
            terrain = manager.get_loaded(ahead)
            if terrain is not None:
                world.chunk(ahead, terrain=terrain)
            sim.step((forward,))
            new_x, new_y, new_z = actor.pos
            floor = manager.ground_height(new_x, new_z)
            unready += floor is None
            penetrations += floor is not None and new_y - actor.half[1] < floor - .02
            passed_coords.add(chunk_at(new_x, new_z))
            speed_error = max(speed_error, abs(hypot(new_x - old_x, new_z - old_z) / DT - speed))
            manager.visit(actor.pos)
        turn_coord = chunk_at(actor.pos[0], actor.pos[2])
        for _ in range(inputs['max_reverse_ticks']):
            old_x, _, old_z = actor.pos
            ahead = chunk_at(old_x - reverse_x * DT, old_z)
            terrain = manager.get_loaded(ahead)
            if terrain is not None:
                world.chunk(ahead, terrain=terrain)
            sim.step((reverse,))
            new_x, new_y, new_z = actor.pos
            floor = manager.ground_height(new_x, new_z)
            unready += floor is None
            penetrations += floor is not None and new_y - actor.half[1] < floor - .02
            manager.visit(actor.pos)
            if floor is not None and abs(new_y - actor.half[1] - floor) < .02:
                landed = new_x < old_x and chunk_at(new_x, new_z)[0] < turn_coord[0]
                break
    return {
        'new_chunks': len(passed_coords) - 1,
        'unready_steps': unready,
        'penetrations': penetrations,
        'landing': landed,
        'max_straight_speed_error_m_s': speed_error,
        'evidence': {'generation_p99_ms': p99 * 1000, 'turn_chunk': turn_coord, 'last_position': actor.pos},
    }
