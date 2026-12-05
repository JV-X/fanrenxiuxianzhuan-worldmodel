"""正式题的生产入口。每题独立重建初态，评分判据来自冻结清单。"""

from math import hypot, isfinite, radians, tan

import numpy as np

from worldmodel.exams import scenarios_chunks, scenarios_contacts, scenarios_nature
from worldmodel.schema.protocol import Action
from worldmodel.schema.units import AIR_CELL_M, AIR_CELLS, CHUNK_SIZE_M, SURFACE_CELL_M, SURFACE_CELLS
from worldmodel.schema.world_state import Entity, WorldKey
from worldmodel.exams.scenarios_backend import create_simulator, create_world


def _flat(seed, entities=(), *, coords=((0, 0),)):
    world = create_world(WorldKey(seed), flat_ground=0.)
    for coord in coords:
        world.chunk(coord)
    for values in entities:
        world.add(Entity(**values))
    return create_simulator(world)


def _advance(sim, ticks, actions=()):
    events = []
    for _ in range(ticks):
        events.extend(sim.step(actions))
    return events


def _count(events, kind, target=None):
    return sum(event.kind == kind and (target is None or event.target == target) for event in events)


def _player(world, position, mass=75, name='rider'):
    entity = Entity(name, 'flesh', position, mass=mass, kind='player')
    world.add(entity)
    return entity


def _bottom(entity):
    return entity.pos[1] - entity.half[1]


def _offset(position, vector):
    return tuple(a + b for a, b in zip(position, vector, strict=True))


def _initial_water(chunk, key, depth):
    # 湖床题的水域是初生水域。只设置 water_depth 相当于在平地倒水。
    chunk.base_water_depth[key] = depth
    chunk.water_depth[key] = depth


def _floor_penetration(world, *entities):
    return max(
        max(0., world.surface(entity.pos[0], entity.pos[2]).height - _bottom(entity))
        for entity in entities
    )


def three_slope_benches(seed, setup):
    distances = []
    for angle, wetness in zip(setup['angles'], setup['soil_wetness'], strict=True):
        sim = _flat(seed)
        world = sim.world
        chunk = world.chunk((0, 0))
        start = setup['position']
        chunk.height[:] = (np.arange(SURFACE_CELLS + 1) * SURFACE_CELL_M - start[0]) * tan(radians(angle))
        chunk.soil_wetness.fill(wetness)
        actor = _player(world, start, setup['mass'])
        _advance(sim, setup['ticks'])
        distances.append(start[0] - actor.pos[0])
    gentle, dry, wet, cliff = distances
    return {
        'gentle_displacement_m': abs(gentle),
        'dry_slide_m': dry,
        'wet_minus_dry_m': wet - dry,
        'steep_minus_wet_m': cliff - wet,
    }


def basin_shoal(seed, setup):
    distances = []
    for depth in setup['depths']:
        sim = _flat(seed)
        _initial_water(sim.world.chunk((0, 0)), np.s_[:, :], depth)
        actor = _player(sim.world, setup['start'], setup['player_mass'])
        _advance(sim, setup['wade_ticks'], (Action('move', actor.id, vector=(1, 0, 0)),))
        distances.append(actor.pos[0] - setup['start'][0])
    sim = _flat(seed, setup['entities'])
    world = sim.world
    _initial_water(world.chunk((0, 0)), np.s_[:, :], setup['basin_depth'])
    crate, iron = world.entities['crate'], world.entities['iron']
    penetration = 0.
    for _ in range(setup['float_ticks']):
        sim.step()
        penetration = max(penetration, _floor_penetration(world, crate, iron))
    current = _flat(seed, setup['current_entities'], coords=((0, 0), (1, 0)))
    for region in ((0, 0), (1, 0)):
        bed = current.world.chunk(region)
        bed.surface_material = setup['current_bed_material']
        _initial_water(bed, np.s_[:, :], setup['basin_depth'])
        bed.water_flow[..., 0] = setup['current_speed']
    _advance(current, setup['current_ticks'])
    drifted = current.world.entities['floating-wood']
    anchored = current.world.entities['submerged-iron']
    return {
        'dry_minus_shallow_m': distances[0] - distances[1],
        'shallow_minus_wade_m': distances[1] - distances[2],
        'deep_swim': actor.stance in {'swim', 'swimming', 'afloat', 'floating'},
        'crate_bottom_m': _bottom(crate),
        'iron_bottom_m': _bottom(iron),
        'max_penetration_m': penetration,
        'wood_crosses_current_boundary': drifted.pos[0] >= CHUNK_SIZE_M,
        'wood_side_speed_m_s': abs(drifted.vel[2]),
        'iron_drift_m': abs(anchored.pos[0] - setup['current_entities'][1]['pos'][0]),
    }


def rock_press_and_stack(seed, setup):
    press = _flat(seed, setup['entities'][:4])
    stack = _flat(seed, setup['entities'][4:])
    _advance(press, setup['press_ticks'])
    _advance(stack, setup['stack_setup_ticks'])
    objects = press.world.entities
    stack_entities = stack.world.entities
    base = stack_entities['stack-base']
    mid, top = stack_entities['stack-mid'], stack_entities['stack-top']
    operator = _player(stack.world, _offset(base.pos, (0., 0., 2.0)))
    original_heights = mid.pos[1], top.pos[1]
    stack.step((Action('pickup', target=base.id, source=operator.id),))
    return {
        'crate_broken': objects['crate-base'].integrity == 0 and not objects['crate-base'].solid,
        'stone_intact': (
            objects['stone-base'].integrity == 1 and objects['above-stone'].support_parent == 'stone-base'
        ),
        'unsupported_fall': all(
            obj.pos[1] < height and obj.vel[1] < 0
            for obj, height in zip((mid, top), original_heights, strict=True)
        ),
    }


def wall_flight_and_flame(seed, setup):
    wall = setup['wall']
    wood = setup['wood']
    sim = _flat(seed, (wall, wood))
    pilot = _player(sim.world, setup['pilot'])
    action = Action('waypoint', pilot.id, vector=(1., 0., 0.), amount=setup['speed'])
    _advance(sim, setup['ticks_speed'], (action,))
    displacement = pilot.pos[0] - setup['pilot'][0]
    penetration = 0.
    west_face = wall['pos'][0] - wall['half'][0]
    for _ in range(setup['ticks_wall']):
        sim.step((action,))
        penetration = max(penetration, pilot.pos[0] + pilot.half[0] - west_face)

    def heating(clear):
        offset = (0., 0., setup['open_z_offset'] if clear else 0.)
        target = {**wood, 'pos': _offset(wood['pos'], offset)}
        test = _flat(seed, (wall, target))
        tree = test.world.entities[wood['id']]
        control = _flat(seed, (wall, target))
        control.step()
        test.step((Action('fire', position=_offset(setup['flame_start'], offset),
                          vector=setup['flame_vector'], amount=setup['flame_amount']),))
        return tree.temp - control.world.entities[wood['id']].temp

    return {
        'exact_speed_error_m': abs(displacement - setup['speed']),
        'wall_penetration_m': penetration,
        'blocked_heat_c': heating(False),
        'open_heat_c': heating(True),
    }


def drop_and_impact(seed, setup):
    sim = _flat(seed)
    world = sim.world
    chunk = world.chunk((0, 0))
    chunk.surface_material = 'rock'
    starts = [(setup['fall_x'], setup['fall_height'], setup['rock_z']),
              (setup['fall_x'], setup['fall_height'], setup['water_z']),
              (setup['fall_x'], setup['fall_height'], setup['textile_z'])]
    _, row, col = world.surface_cell(starts[1][0], starts[1][2])
    _initial_water(chunk, np.s_[row-1:row+2, col-1:col+2], setup['lake_depth'])
    rock = _player(world, starts[0], setup['striker_mass'], 'stone-fall')
    water = _player(world, starts[1], setup['striker_mass'], 'water-fall')
    cloth = Entity('textile', 'cloth', starts[2], mass=.05)
    world.add(cloth)
    lag = penetration = 0.
    for step in range(1, setup['ticks'] + 1):
        sim.step()
        if step == setup['ticks'] // 6:
            lag = cloth.pos[1] - rock.pos[1]
        penetration = max(penetration, _floor_penetration(world, rock, water, cloth))
    bounce = _flat(seed, setup['bounce_entities'])
    bounce.world.chunk((0, 0)).surface_material = 'rock'
    balls = tuple(bounce.world.entities[item['id']] for item in setup['bounce_entities'])
    bounce_peaks = [0., 0.]
    for _ in range(setup['bounce_ticks']):
        bounce.step()
        for index, ball in enumerate(balls):
            bounce_peaks[index] = max(bounce_peaks[index], ball.vel[1])
    return {
        'cloth_fall_lags_m': lag,
        'stone_damage_greater': rock.health < water.health and water.health > 0.,
        'metal_bounce_advantage_m_s': bounce_peaks[0] - bounce_peaks[1],
        'vertical_speed_after_settling_m_s': max(abs(ball.vel[1]) for ball in balls),
        'evidence': {'stone_health': rock.health, 'water_health': water.health},
        'max_penetration_m': penetration,
    }


def ridge_vs_corridor(seed, setup):
    wind_speeds = []
    body_signal_error = 0.
    for barriers in (setup['ridge'], setup['corridor'], []):
        sim = _flat(seed, barriers)
        coat = Entity('coat', 'cloth', setup['sample'], static=True, solid=False, kind='player')
        sim.world.add(coat)
        sim.step((Action('wind', vector=setup['wind']),))
        _advance(sim, setup['ticks'] - 1)
        wind = sim.world.ambient(coat.pos).wind
        wind_speeds.append(hypot(*wind))
        body_signal_error = max(
            body_signal_error,
            hypot(*(actual - expected for actual, expected in zip(sim.records.render[coat.id].wind, wind, strict=True))),
        )
    leeward, corridor, open_air = wind_speeds
    return {
        'leeward_m_s': leeward,
        'corridor_m_s': corridor,
        'corridor_minus_open_m_s': corridor - open_air,
        'body_signal_error_m_s': body_signal_error,
    }


def _smoke_centroid(smoke):
    planar = smoke.sum(axis=0)
    positions = (np.arange(AIR_CELLS) + .5) * AIR_CELL_M
    weight = float(planar.sum())
    if weight <= 0.:
        return float('nan'), float('nan')
    return float(np.dot(planar.sum(axis=0), positions) / weight), float(np.dot(planar.sum(axis=1), positions) / weight)


def quarter_turn_smoke_and_boxes(seed, setup):
    sim = _flat(seed, setup['entities'])
    world = sim.world
    source, box, boulder = (world.entities[item['id']] for item in setup['entities'])
    box_x, boulder_x = box.pos[0], boulder.pos[0]
    smoke = world.chunk((0, 0)).smoke
    sim.step((Action('wind', vector=setup['wind_before']),))
    _advance(sim, setup['pre_ticks'] - 1)
    before_x, before_z = _smoke_centroid(smoke)
    box_distance = box.pos[0] - box_x
    boulder_distance = abs(boulder.pos[0] - boulder_x)
    sim.step((Action('wind', vector=setup['wind_after']),))
    gain_z = _smoke_centroid(smoke)[1] - before_z
    for _ in range(setup['switch_ticks'] - 1):
        sim.step()
        gain_z = max(gain_z, _smoke_centroid(smoke)[1] - before_z)
    vx, _, vz = world.ambient(source.pos).wind
    return {
        'initial_smoke_x_offset_m': before_x - source.pos[0],
        'turn_smoke_positive_z_m': gain_z,
        'turn_wind_dominates_z': vz > abs(vx),
        'box_displacement_m': box_distance,
        'boulder_displacement_m': boulder_distance,
    }


def still_and_windy_mist(seed, setup):
    scene_values = []
    for windy in (False, True):
        sim = _flat(seed)
        chunk = sim.world.chunk((0, 0))
        _initial_water(chunk, np.s_[:, :], setup['water_depth'])
        chunk.base_temp = setup['base_temp']
        chunk.base_humidity = setup['humidity']
        _advance(sim, setup['grow_ticks'])
        initial = sim.world.ambient(setup['sample']).fog
        sim.step((Action('wind', vector=setup['wind']),) if windy else ())
        _advance(sim, setup['clear_ticks'] - 1)
        scene_values.append((initial, sim.world.ambient(setup['sample']).fog))
    return {
        'mist_before': min(initial for initial, _ in scene_values),
        'windy_mist_after': scene_values[1][1],
        'still_minus_windy': scene_values[0][1] - scene_values[1][1],
    }


def plain_rain(seed, setup):
    coord = tuple(setup['context_chunk'])
    sim = _flat(seed, coords=(coord,))
    world = sim.world
    action = Action('weather', vector=(setup['rain'], setup['storm'], 0.), region=setup['rain_target'])
    lightning = _count(sim.step((action,)), 'lightning')
    cell = world.chunk(coord)
    min_rain = 1.
    max_storm = 0.
    for step in range(1, setup['ticks']):
        lightning += _count(sim.step(), 'lightning')
        if step >= 3 * 24:
            min_rain = min(min_rain, float(cell.rain[1, 8, 8]))
        max_storm = max(max_storm, float(cell.storm[1, 8, 8]))
    return {
        'simulated_ticks': world.tick,
        'observed_min_rain': min_rain,
        'observed_max_storm': max_storm,
        'lightning_events': lightning,
    }


def thunder_fir_and_pond(seed, setup):
    natural = _flat(seed, (setup['fir'], setup['control']))
    events = list(natural.step((Action('weather', vector=setup['storm_vector']),)))
    events.extend(_advance(natural, setup['natural_ticks'] - 1))
    pond = _flat(seed, setup['targets'])
    row, col = setup['pond_cell']
    _initial_water(pond.world.chunk((0, 0)), (row, col), setup['pond_depth'])
    strike = pond.step((Action('lightning', position=setup['strike_position']),))
    wet = pond.world.entities['wet-player']
    dry = pond.world.entities['dry-player']
    return {
        'natural_fir_strike_events': _count(events, 'lightning', setup['fir']['id']),
        'pond_shock_events': _count(strike, 'electric_shock', wet.id),
        'shore_shock_events': _count(strike, 'electric_shock', dry.id),
        'pond_health_loss': 100. - wet.health,
        'shore_health_loss': 100. - dry.health,
    }


def rolling_rain_edge(seed, setup):
    region = tuple(setup['region'])
    sim = _flat(seed, coords=(region, (region[0] + 1, region[1])))
    world = sim.world
    core = setup['core']
    initial = world.ambient(core)
    weather = Action('weather', vector=(setup['rain'], 0., 0.), region=region, duration=setup['weather_steps'])
    wind = Action('wind', vector=setup['wind'], region=region, duration=setup['weather_steps'])
    sim.step((weather, wind))
    rain_curve = [initial.rain, world.ambient(core).rain]
    for _ in range(setup['weather_steps'] - 1):
        sim.step()
        rain_curve.append(world.ambient(core).rain)
    during = world.ambient(core)
    edge = [world.ambient(setup[name]).rain for name in ('core', 'near_wet', 'near_dry', 'outside')]
    for _ in range(setup['recovery_steps']):
        sim.step()
        rain_curve.append(world.ambient(core).rain)
    after = world.ambient(core)
    return {
        'rain_max_step_jump': max(abs(a - b) for a, b in zip(rain_curve, rain_curve[1:])),
        'edge_rain_gradient': all(a > b for a, b in zip(edge, edge[1:])),
        'local_humidity_gain': during.humidity - initial.humidity,
        'rain_decreased': 0 <= after.rain < during.rain,
        'wind_decreased': hypot(*after.wind) < hypot(*during.wind),
    }


def ignition_and_quench_brackets(seed, setup):
    parameters = setup['samples']
    entities = [
        dict(id=sample['id'], material='dry_wood', pos=position, static=True,
             burning=sample['burning'], temp=sample['temp'])
        for sample, position in zip(parameters, setup['positions'], strict=True)
    ]
    sim = _flat(seed, entities)
    first = sim.step()
    boundary_hits = sum(
        sim.world.entities[sample['id']].burning is sample['want']
        for sample in parameters
    )
    first_edge_errors = sum(
        int(_count(first, sample['edge'], sample['id']) != int(sample['burning'] != sample['want']))
        for sample in parameters
    )
    events = list(first)
    early_quenches = 0
    for _ in range(setup['ticks'] - 1):
        step_events = sim.step()
        early_quenches += sum(
            sim.world.entities[event.target].temp >= setup['extinguish_temp_c']
            or sim.world.entities[event.target].fire_intensity > 0.
            for event in step_events if event.kind == 'extinguish'
        )
        events.extend(step_events)
    flicker_errors = early_quenches
    for sample in parameters:
        target = sample['id']
        want_ignitions = int(not sample['burning'] and sample['want'])
        flicker_errors += abs(_count(events, 'ignition', target) - want_ignitions)
        flicker_errors += max(0, _count(events, 'extinguish', target) - int(sample['burning'] or sample['want']))
    return {'boundary_hits': boundary_hits, 'first_edge_errors': first_edge_errors, 'flicker_errors': flicker_errors}


def pine_sweep_across_rain(seed, setup):
    trees = [
        dict(id=name, material='dry_wood', pos=setup[name + '_position'], wetness=setup[name + '_wetness'],
             half=(.5, 1.5, .5), static=True)
        for name in ('dry', 'wet')
    ]
    sim = _flat(seed, trees)
    sim.step((Action('weather', vector=(setup['rain'], 0., 0.), region=setup['rain_region']),))
    _advance(sim, setup['settle_ticks'] - 1)
    shots = tuple(Action('fire', position=_offset(tree['pos'], setup['flame_start_offset']),
                         vector=setup['flame_vector'], amount=setup['flame_amount']) for tree in trees)
    events = _advance(sim, setup['fire_ticks'], shots)
    dry, wet = (sim.world.entities[name] for name in ('dry', 'wet'))
    return {
        'dry_ignite_events': _count(events, 'ignition', dry.id),
        'wet_ignite_events': _count(events, 'ignition', wet.id),
        'wet_remains_cooler': wet.temp < dry.temp,
    }


def underwater_fireline(seed, setup):
    sim = _flat(seed, (dict(id='submerged', material='dry_wood', static=True, pos=setup['target']),))
    for row, col in setup['pond_cells']:
        _initial_water(sim.world.chunk((0, 0)), (row, col), setup['depth'])
    shots = tuple(Action('fire', source=f'flame-{index}', position=setup['start'],
                         vector=setup['flame_vector'], amount=amount)
                  for index, amount in enumerate(setup['flame_amounts']))
    target = sim.world.entities['submerged']
    burning_ticks = 0
    events = []
    state_valid = True
    min_submersion = float('inf')
    for step in range(setup['ticks']):
        actions = shots if step else (*shots, Action('weather', vector=(setup['rain'], 0., 0.)))
        events.extend(sim.step(actions))
        burning_ticks += target.burning
        state_valid &= 0. <= target.wetness <= 1. and isfinite(target.temp)
        x, y, z = target.pos
        floor = sim.world.surface(x, z)
        min_submersion = min(min_submersion, floor.water_depth + floor.height - y - target.half[1])
    return {
        'submerged_ignite_events': _count(events, 'ignition', target.id),
        'submerged_burning_ticks': burning_ticks,
        'submerged_steam_events': _count(events, 'steam'),
        'wetness_in_bounds': state_valid,
        'minimum_submersion_m': min_submersion,
    }


def iron_contact_then_quench(seed, setup):
    sim = _flat(seed, (
        dict(id='iron', material='metal', static=True, temp=setup['iron_temp'], pos=setup['iron_position']),
        dict(id='wood', material='dry_wood', static=True, temp=setup['wood_temp'], pos=setup['wood_position']),
    ))
    iron = sim.world.entities['iron']
    burning_ticks = 0
    events = []
    for _ in range(setup['heat_ticks']):
        step_events = sim.step()
        events.extend(step_events)
        burning_ticks += iron.burning
        if _count(step_events, 'ignition', 'wood'):
            break
    row, col = setup['pond_cell']
    _initial_water(sim.world.chunk((0, 0)), (row, col), setup['pond_depth'])
    iron.pos = tuple(setup['quench_position'])
    quenched = sim.step()
    return {
        'wood_ignite_events': _count(events, 'ignition', 'wood'),
        'iron_burning_ticks': burning_ticks + iron.burning,
        'quenched_temp_c': iron.temp,
        'quench_steam_events': _count(quenched, 'steam', iron.id),
    }


def cave_canopy_storm(seed, setup):
    sim = _flat(seed, setup['entities'])
    world = sim.world
    world.chunk((0, 0)).base_temp = setup['base_temp']
    sim.step((Action('weather', vector=(setup['rain'], 0., 0.)), Action('wind', vector=setup['wind'])))
    _advance(sim, setup['ticks'] - 1)
    opened, eave, cave = (world.entities[name + '-sample'] for name in ('open', 'eave', 'cave'))
    open_air, eave_air, cave_air = (world.ambient(item.pos) for item in (opened, eave, cave))
    open_wind = hypot(*open_air.wind)
    return {
        'open_roof': open_air.roof,
        'eave_roof': eave_air.roof,
        'cave_roof': cave_air.roof,
        'cave_wetness_gain': cave.wetness,
        'wetness_open_gt_eave_gt_cave': opened.wetness > eave.wetness > cave.wetness,
        'cave_wind_ratio': hypot(*cave_air.wind) / open_wind if open_wind else float('nan'),
        'cave_temp_nearer_16': abs(cave_air.temp - 16.) < abs(open_air.temp - 16.),
    }


def thin_ice_skid_break_thaw(seed, setup):
    sim = _flat(seed)
    world = sim.world
    chunk = world.chunk((0, 0))
    chunk.base_temp = setup['freezing_base_temp']
    _initial_water(chunk, np.s_[:16, :], setup['pond_depth'])
    _advance(sim, setup['grow_ticks'])
    ice_grown = float(np.max(chunk.ice))
    chunk.ice[:16, :] = setup['support_ice_thickness']
    left, right = setup['positions']
    light = Entity('light', 'dry_wood', left, mass=setup['light_mass'], vel=(setup['skid_vx'], 0., 0.))
    heavy = Entity('heavy', 'rock', right, mass=setup['heavy_mass'])
    dry = Entity('dry', 'dry_wood', setup['control_position'], mass=setup['light_mass'], vel=light.vel)
    for item in (light, heavy, dry):
        world.add(item)
    events = _advance(sim, setup['skid_ticks'])
    light_ice = world.surface(light.pos[0], light.pos[2]).ice
    light_supported = light_ice >= setup['support_ice_thickness'] and _bottom(light) >= setup['pond_depth']
    _, broken_row, broken_col = world.surface_cell(right[0], right[2])
    ice_broken = (
        float(chunk.ice[broken_row, broken_col]) < setup['support_ice_thickness']
        and _count(events, 'ice_break', heavy.id) == 1
    )
    landed_below = _bottom(heavy) < setup['pond_depth']
    skid_distance = (light.pos[0] - left[0]) - (dry.pos[0] - setup['control_position'][0])
    chunk.base_temp = setup['warm_base_temp']
    _advance(sim, setup['melt_ticks'])
    return {
        'naturally_grown_ice_m': ice_grown,
        'ice_skid_minus_ground_m': skid_distance,
        'light_ice_intact': light_supported,
        'heavy_ice_broken': ice_broken,
        'heavy_below_ice': landed_below,
        'melted_ice_m': float(np.max(chunk.ice)),
    }


def run_case(case):
    from worldmodel.exams.scenarios_records import two_banks_late_fire

    runners = {
        'river_road_reentry': scenarios_chunks.river_road_reentry,
        'sword_roundtrip': scenarios_chunks.sword_roundtrip,
        'three_slope_benches': three_slope_benches,
        'basin_shoal': basin_shoal,
        'rock_press_and_stack': rock_press_and_stack,
        'wall_flight_and_flame': wall_flight_and_flame,
        'drop_and_impact': drop_and_impact,
        'ridge_vs_corridor': ridge_vs_corridor,
        'quarter_turn_smoke_and_boxes': quarter_turn_smoke_and_boxes,
        'still_and_windy_mist': still_and_windy_mist,
        'plain_rain_global': plain_rain,
        'plain_rain_local': plain_rain,
        'thunder_fir_and_pond': thunder_fir_and_pond,
        'rolling_rain_edge': rolling_rain_edge,
        'ignition_and_quench_brackets': ignition_and_quench_brackets,
        'pine_sweep_across_rain': pine_sweep_across_rain,
        'underwater_fireline': underwater_fireline,
        'iron_contact_then_quench': iron_contact_then_quench,
        'cave_canopy_storm': cave_canopy_storm,
        'thin_ice_skid_break_thaw': thin_ice_skid_break_thaw,
        'two_banks_late_fire': two_banks_late_fire,
        'ridge_flight_through_day': scenarios_nature.ridge_flight_through_day,
        'cave_campfire_material_samples': scenarios_nature.cave_campfire_material_samples,
        'hillside_runoff': scenarios_nature.hillside_runoff,
    }
    case_id = case['id']
    if case_id in runners:
        return runners[case_id](case['seed'], case['inputs'])
    contact_runners = {
        'quarry_floor': scenarios_contacts.quarry_floor,
        'collisions_and_reversal': scenarios_contacts.collisions_and_reversal,
        'thin_panel_and_rock': scenarios_contacts.thin_panel_and_rock,
        'mounted_drop_and_sealed_box': scenarios_contacts.mounted_drop_and_sealed_box,
    }
    return contact_runners[case_id](case['seed'], case['inputs'], _flat)
