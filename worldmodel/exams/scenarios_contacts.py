from worldmodel.schema.protocol import Action
from worldmodel.schema.units import DT
from worldmodel.schema.world_state import Entity


def quarry_floor(seed, config, make_scene):
    sim = make_scene(seed)
    world = sim.world
    x, z = config['strike_xz']
    depths = []
    min_clearance = float('inf')
    for number in range(config['strikes']):
        floor = world.surface(x, z).height
        # 在同一试验点补入同规格冲击岩块，先前冲击仍留有真实碎片。
        rock = Entity(f'ram-{number}', 'rock', (x, floor + config['release_above_floor'], z),
                      mass=config['mass'], vel=(0., -config['strike_speed'], 0.))
        world.add(rock)
        sim.step()
        depths.append(world.surface(x, z).height)
        under_rock = world.surface(rock.pos[0], rock.pos[2]).height
        min_clearance = min(min_clearance, rock.pos[1] - rock.half[1] - under_rock)
        del world.entities[rock.id]
    return {
        'first_crater_m': -depths[0],
        'bedrock_floor_m': depths[-1],
        'bedrock_stays_fixed': depths[-1] == depths[-2] and min(depths) == depths[-1],
        'minimum_clearance_m': min_clearance,
        'remembered_terrain_delta': (0, 0) in sim.records.terrain_deltas,
    }


def collisions_and_reversal(seed, config, make_scene):
    pushed = make_scene(seed, config['push_objects'])
    actions = (Action('wind', vector=(0., 0., 0.)), *(
        Action('push', obj['id'], vector=(1., 0., 0.), amount=config['force_n'])
        for obj in config['push_objects']
    ))
    pushed.step(actions)
    force_error = max(
        abs(pushed.world.entities[obj['id']].vel[0] - config['force_n'] * DT / obj['mass'])
        for obj in config['push_objects']
    )
    sim = make_scene(seed, config['collision_objects'])
    stone = sim.world.entities['roller']
    crate = sim.world.entities['crate']
    momentum_initial = stone.mass * stone.vel[0] + crate.mass * crate.vel[0]
    sim.step()
    momentum_final = stone.mass * stone.vel[0] + crate.mass * crate.vel[0]
    crate_speed, stone_speed = crate.vel[0], stone.vel[0]
    flyer = Entity('rider', 'flesh', config['flyer_start'], mass=75, kind='player', stance='flying')
    world = sim.world
    world.add(flyer)
    desired = config['speed']
    wind = Action('wind', vector=config['wind'])
    forward = Action('fly', flyer.id, vector=(1, 0, 0), amount=desired)
    reverse = Action('fly', flyer.id, vector=(-1, 0, 0), amount=desired)
    sim.step((wind, forward))
    for _ in range(config['accelerate_ticks'] - 1):
        sim.step((forward,))
    initial_speed = flyer.vel[0]
    sim.step((reverse,))
    first_reverse_speed = flyer.vel[0]
    for _ in range(config['reverse_ticks'] - 1):
        sim.step((reverse,))
    return {
        'crate_faster_than_roller': crate_speed > stone_speed > 0.,
        'momentum_error_kg_m_s': abs(momentum_final - momentum_initial),
        'force_integration_error_m_s': force_error,
        'first_reverse_still_forward': 0. < first_reverse_speed < initial_speed,
        'finally_reverses_m_s': flyer.vel[0],
    }


def thin_panel_and_rock(seed, config, make_scene):
    outcomes = {}
    for material, width in config['barriers']:
        sim = make_scene(seed, (config['projectile'], {
            **config['wall'], 'material': material,
            'half': (width, config['wall_half_span'], config['wall_half_span']),
        }))
        projectile = sim.world.entities[config['projectile']['id']]
        wall = sim.world.entities[config['wall']['id']]
        sim.step()
        outcomes[material] = (projectile.pos[0], projectile.vel[0], wall.integrity)
    thin = outcomes['dry_wood']
    thick = outcomes['rock']
    return {
        'wood_damaged_and_pierced': thin[2] < 1. and thin[0] > config['wall']['pos'][0] and thin[1] > 0.,
        'rock_blocks_motion': thick[0] < config['wall']['pos'][0] and thick[1] <= 0. and thick[2] > 0.,
    }


def mounted_drop_and_sealed_box(seed, config, make_scene):
    sim = make_scene(seed, config['mounted'])
    world = sim.world
    carrier, parcel = world.entities['sword'], world.entities['parcel']
    flight = Action('waypoint', carrier.id, vector=(1, 0, 0), amount=config['speed'])
    sim.step((flight,))
    carrier_delta = carrier.pos[0] - config['mounted'][0]['pos'][0]
    mounted_error = abs(parcel.pos[0] - config['mounted'][1]['pos'][0] - carrier_delta)
    prior_vel = carrier.vel[0]
    sim.step((flight, Action('drop', parcel.id, source=carrier.id)))
    released_vel = parcel.vel[0]
    falling = parcel.vel[1] < 0. and parcel.attached_to is None

    sealed = make_scene(seed, config['sealed'])
    world = sealed.world
    case, sample, control = (world.entities[name] for name in ('case', 'inside', 'outside'))
    advance_case = Action('waypoint', case.id, vector=(1, 0, 0), amount=config['speed'])
    start_sample = sample.pos[0]
    weather = Action('weather', vector=(config['rain'], 0., 0.))
    sealed.step((advance_case, weather))
    position_error = abs(sample.pos[0] - start_sample - config['speed'] * DT)
    for _ in range(config['rain_ticks'] - 1):
        sealed.step()
    return {
        'mounted_error_m': mounted_error,
        'released_speed_error_m_s': abs(released_vel - prior_vel),
        'release_starts_falling': falling,
        'container_follow_error_m': position_error,
        'sealed_moisture_gain': sample.wetness,
        'outside_moisture_gain': control.wetness,
    }
