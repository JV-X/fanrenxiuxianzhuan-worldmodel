from collections import Counter
from dataclasses import asdict
from itertools import combinations
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

from worldmodel.exams.scenarios_backend import create_simulator, create_world, load_simulator
from worldmodel.schema.protocol import Action
from worldmodel.schema.units import chunk_at
from worldmodel.schema.world_state import Entity, WorldKey


def _one_return_route(seed, config, route):
    origin = tuple(config['origin'])
    destination = tuple(config['destination'])
    world = create_world(WorldKey(seed), flat_ground=0.)
    for region in (origin, destination):
        world.chunk(region)
    for key in ('source', 'target', 'moved_object'):
        world.add(Entity(**config[key]))
    sim = create_simulator(world)
    source, target, crate = (world.entities[config[key]['id']] for key in ('source', 'target', 'moved_object'))
    ids = set(world.entities)
    crate_start = crate.pos
    sim.step((Action('push', target=crate.id, vector=config['crate_impulse']),))
    initial_tick = world.tick
    if route != 'present':
        sim.unload(destination)
    observed = []
    for offset in range(1, config['absence_ticks'] + 1):
        actions = ()
        if offset == 1:
            actions = (Action('wind', vector=config['wind']),)
        elif offset == config['ignite_tick']:
            actions = (Action('fire', position=config['ray_start'], vector=config['ray_vector'],
                              amount=config['heat_amount']),)
        elif offset == config['water_tick']:
            actions = (Action('water', target=target.id, position=target.pos, amount=config['water_amount']),)
        observed.extend(sim.step(actions))
        if route == 'split' and offset == config['split_tick']:
            sim.restore(destination)
            sim.unload(destination)
    if route != 'present':
        sim.restore(destination)
    final = world.entities[target.id]
    # 重复回访同一激活区不应重放已消费的事件。
    before_retry = set(sim.records.events)
    sim.restore(destination)
    repeat_new_events = sim.records.events.keys() - before_retry

    heat = [event for event in sim.records.crossings
            if event.kind == 'heat' and event.source == source.id and event.target == target.id
            and event.from_region == origin and event.to_region == destination]
    edges = tuple(sorted(event.key for event in sim.records.events.values()
                         if event.kind in {'ignition', 'extinguish'} and event.target == target.id))
    edge_counts = Counter(key[1] for key in edges)
    observed_counts = Counter(event.key for event in observed)
    duplicate_events = sum(count - 1 for count in observed_counts.values()) + len(repeat_new_events)
    first_heat_tick = min((event.tick for event in heat), default=world.tick + 1)
    ghost_events = sum(
        event.target not in world.entities or event.tick < first_heat_tick
        or not isfinite(event.strength) or event.strength <= 0.
        for event in sim.records.events.values()
        if event.target == target.id and event.kind in {'ignition', 'extinguish'}
    )
    ghost_events += sum(abs(edge_counts[kind] - 1) for kind in ('ignition', 'extinguish'))
    target_transients = sum(chunk_at(event.position[0], event.position[2]) == destination
                            for event in sim.records.transients.values())
    with TemporaryDirectory() as directory:
        path = Path(directory) / 'return.json'
        sim.save(path)
        loaded = load_simulator(path)
        reload_exact = (
            loaded.world.tick == world.tick
            and loaded.world.key == world.key
            and loaded.records.events == sim.records.events
            and loaded.records.crossings == sim.records.crossings
            and {name: asdict(entity) for name, entity in loaded.world.entities.items()}
            == {name: asdict(entity) for name, entity in world.entities.items()}
        )
    return {
        'heat_window': bool(heat) and all(
            initial_tick + config['ignite_tick'] <= event.tick <= initial_tick + config['absence_ticks']
            for event in heat
        ),
        'identity': world.entities.keys() == ids,
        'entity_count': len(world.entities),
        'moved_and_preserved': world.entities[crate.id].pos != crate_start and crate.id in sim.records.entity_deltas,
        'reload_exact': reload_exact,
        'char': float(final.char_level),
        'temperature': float(final.temp),
        'wetness': float(final.wetness),
        'first_heat_tick': int(first_heat_tick),
        'crate_pos': tuple(map(float, world.entities[crate.id].pos)),
        'qualitative': (final.burning, final.integrity <= 0, final.solid),
        'edges': edges,
        'duplicate_events': int(duplicate_events),
        'ghost_events': int(ghost_events),
        'target_transients': int(target_transients),
        'observed_quench_steam': sum(event.kind == 'steam' and event.target == target.id for event in observed),
    }


def two_banks_late_fire(seed, config):
    modes = ('present', 'away', 'split')
    routes = [_one_return_route(seed, config, mode) for mode in modes]
    evidence_fields = ('char', 'temperature', 'wetness', 'edges', 'first_heat_tick', 'crate_pos', 'entity_count', 'qualitative')
    tolerances = (
        ('char', config['char_tolerance']),
        ('temperature', config['temp_tolerance_c']),
        ('wetness', config['wetness_tolerance']),
    )
    return {
        'crossing_in_expected_window': all(route['heat_window'] for route in routes),
        'all_modes_charred': all(route['char'] > 0. for route in routes),
        'qualitative_equal': all(route['qualitative'] == routes[0]['qualitative'] for route in routes)
                             and not routes[0]['qualitative'][0],
        'identity_conserved': all(route['identity'] and route['moved_and_preserved'] for route in routes),
        'moved_crate_position_equal': all(route['crate_pos'] == routes[0]['crate_pos'] for route in routes),
        'state_within_tolerances': all(
            abs(left[field] - right[field]) <= tolerance
            for left, right in combinations(routes, 2)
            for field, tolerance in tolerances
        ),
        'return_events_equal': all(route['edges'] == routes[0]['edges'] for route in routes),
        'duplicate_events': sum(route['duplicate_events'] for route in routes),
        'ghost_events': sum(route['ghost_events'] for route in routes),
        'live_temporary_events': sum(route['target_transients'] for route in routes),
        'onscreen_quench_steam': int(routes[0]['observed_quench_steam']),
        'save_reload_exact': all(route['reload_exact'] for route in routes),
        'evidence': {
            mode: {key: route[key] for key in evidence_fields}
            for mode, route in zip(modes, routes, strict=True)
        },
    }
