"""额外的自然规则正式题，由清单提供独立的场景输入。"""

import numpy as np

from worldmodel.exams.scenarios_backend import create_simulator, create_world
from worldmodel.schema.protocol import Action, entity_from_dict
from worldmodel.schema.units import SURFACE_CELL_M
from worldmodel.schema.world_state import Entity, WorldKey
from worldmodel.sim.stage_a_environment import sound_level


def ridge_flight_through_day(seed, setup):
    ground = setup['ground_height']
    world = create_world(WorldKey(seed), flat_ground=ground)
    actor = Entity(**setup['rider'])
    world.add(actor)
    sim = create_simulator(world)
    default_day_ticks = world.day_ticks
    world.day_ticks = setup['day_ticks']
    air_layers = [world.ambient_cell(position)[1] for position in setup['air_layer_probes']]
    climb = Action('fly', actor.id, vector=(0., 1., 0.))
    descend = Action('fly', actor.id, vector=(0., -1., 0.))
    max_top = low_speed = high_speed = 0.
    first_high_speed = None
    prior_speed = actor.vel[1]
    high_speed_drop = 0.
    lights, temperatures = [], []
    clock_gaps = 0
    for tick in range(1, world.day_ticks + 1):
        climbing = tick <= setup['climb_ticks']
        sim.step((climb if climbing else descend,))
        clock_gaps += world.tick != tick
        air = world.ambient(setup['day_probe'])
        lights.append(air.light)
        temperatures.append(air.temp)
        top = actor.pos[1] + actor.half[1] - ground
        max_top = max(top, max_top)
        speed = actor.vel[1]
        if climbing and top <= 600.:
            low_speed = max(speed, low_speed)
        if climbing and 700. <= top < 740. and first_high_speed is None:
            first_high_speed = speed
        if climbing and top > 740.:
            high_speed = max(speed, high_speed)
        if climbing and top > 600.:
            high_speed_drop = max(high_speed_drop, prior_speed - speed)
        prior_speed = speed

    noon = world.day_ticks // 2 - 1
    return {
        'default_day_ticks': default_day_ticks,
        'clock_gaps': clock_gaps,
        'four_layers_in_order': air_layers == [0, 1, 2, 3],
        'top_relative_m': max_top,
        'below_soft_ceiling_velocity_m_s': low_speed,
        'mid_ceiling_velocity_m_s': first_high_speed,
        'high_ceiling_velocity_m_s': high_speed,
        'greatest_single_tick_climb_speed_drop_m_s': high_speed_drop,
        'end_relative_m': actor.pos[1] - ground,
        'end_descent_velocity_m_s': actor.vel[1],
        'night_light': min(lights),
        'noon_light': lights[noon],
        'noon_minus_midnight_temp_c': temperatures[noon] - temperatures[-1],
        'midnight_temp_drift_c': abs(temperatures[0] - temperatures[-1]),
        'noon_is_light_and_temperature_peak': lights[noon] == max(lights) and temperatures[noon] == max(temperatures),
    }


def cave_campfire_material_samples(seed, setup):
    world = create_world(WorldKey(seed), flat_ground=0.)
    for values in setup['barriers']:
        world.add(Entity(**values))
    source = Entity(**setup['campfire'])
    world.add(source)
    sim = create_simulator(world)
    sim.step()
    near, open_path, shaded = [tuple(position) for position in setup['probes']]
    near_before = world.ambient(near).light
    shade_before = world.ambient(shaded).light
    events = list(sim.step((Action('fire', **setup['fire_action']),)))
    for _ in range(setup['fire_ticks']):
        events.extend(sim.step())
    campfire_sound = [event for event in events if event.kind == 'sound' and event.source == source.id]
    if campfire_sound:
        event = campfire_sound[0]
        sound = [sound_level(world, event.position, point, event.strength, source=source.id)
                 for point in (near, open_path, shaded)]
    else:
        sound = [0.] * 3

    specimens = create_world(WorldKey(seed), flat_ground=0.)
    accepted = set()
    for values in setup['specimens']:
        item = entity_from_dict(values)
        specimens.add(item)
        accepted.add(item.material)
    trial = create_simulator(specimens)
    trial.step()
    invalid_records_accepted = 0
    for values in setup['invalid_specimens']:
        try:
            specimens.add(entity_from_dict(values))
        except (TypeError, ValueError):
            continue
        invalid_records_accepted += 1

    return {
        'materials_loaded': len(accepted),
        'ignition_materials_match': {item.material for item in specimens.entities.values() if item.burning}
                                    == set(setup['expected_ignition']),
        'invalid_records_accepted': invalid_records_accepted,
        'campfire_sound_count': len(campfire_sound),
        'near_sound_stronger': sound[0] > sound[1] > 0.,
        'rock_wall_sound_ratio': sound[2] / sound[1] if sound[1] else None,
        'cave_light_gain': world.ambient(near).light - near_before,
        'behind_wall_light_gain': world.ambient(shaded).light - shade_before,
    }


def hillside_runoff(seed, setup):
    world = create_world(WorldKey(seed), flat_ground=setup['outer_ground_height'])
    chunk = world.chunk((0, 0))
    start_row, start_col = setup['channel_origin']
    profile = setup['channel_vertex_heights']
    chunk.height[start_row:start_row + 2, start_col:start_col + len(profile)] = profile
    board = Entity(**setup['board'])
    world.add(board)
    sim = create_simulator(world)
    sim.step((Action('water', **setup['pour_action']),))

    for _ in range(setup['flow_ticks']):
        sim.step()
    basin = tuple(setup['basin_cell'])
    uphill = tuple(setup['uphill_cell'])
    path = tuple(setup['path_cell'])
    summed_depth = float(np.sum(chunk.water_depth))
    trapped_depth = float(chunk.water_depth[basin])
    uphill_depth = float(chunk.water_depth[uphill])
    path_wetness = float(chunk.soil_wetness[path])
    board_wetness = board.wetness
    for _ in range(setup['evaporation_ticks']):
        sim.step()
    return {
        'basin_depth_m': trapped_depth,
        'uphill_depth_m': uphill_depth,
        'downhill_soil_wetness': path_wetness,
        'downhill_board_wetness': board_wetness,
        'water_volume_lost_m3': (summed_depth - float(np.sum(chunk.water_depth))) * SURFACE_CELL_M**2,
        'retained_basin_depth_m': float(chunk.water_depth[basin]),
    }
