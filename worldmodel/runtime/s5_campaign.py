"""把正式修仙开局中的独有角色和物件放在地标附近的实际地面。"""

from math import dist, floor

from worldmodel.chunks.m2_geography import LANDMARKS
from worldmodel.schema.units import CHUNK_SIZE_M, DAY_TICKS, SURFACE_CELL_M, TICK_RATE, chunk_at


PREFIX = 'm2:story:'
GREEN_VIAL = PREFIX + 'ep003-green-vial'
RUIN = PREFIX + 'xutian'
RUIN_CORE = PREFIX + 'xutian-core'
TRIPOD = PREFIX + 'xutian-tripod-ep116'
TRAVEL_PERMIT = PREFIX + 'outer-sea-permit'
SEA_PORTALS = (PREFIX + 'kuixing-port', PREFIX + 'outer-sea-transport-hall')
_CAST = (
    ('core-li-feiyu', 'shenshou-valley', 0, 'seven-mysteries'),
    ('core-qu-hun', 'tainan-market', 1, 'yellow-maple'),
    ('core-wang-chan', 'yan-clan-fortress', 2, 'ghost-spirit'),
    ('core-nan-gong-wan', 'yellow-maple-terrace', 3, 'moon-sect'),
    ('core-ku-yao', 'ancient-battlefield-ruins', 3, 'mulan'),
    ('core-yin-yue', 'luoyun-breakthrough', 3, 'luoyun'),
    ('core-bi-shen-shi', 'huanglong-defense', 4, 'mulan'),
    ('le-shang-shi', 'huanglong-defense', 4, 'mulan'),
    ('armored-pavilion-beast', 'huanglong-defense', 2, 'mulan'),
    ('core-zi-ling', 'coastal-mountain-port', 2, 'star-sea'),
    ('core-wen-qing', 'celestial-city-watergate', 4, 'star-palace'),
    ('ling-yu-ling', 'celestial-city-watergate', 3, 'star-palace'),
    ('core-ling-xiao-feng', 'celestial-sacred-mountain', 4, 'star-palace'),
    ('core-xuan-gu', 'spirit-abyss', 4, 'ghost-spirit'),
    ('core-yuan-yao', 'ice-fire-trial', 3, 'star-sea'),
    ('core-yin-yue-spirit', 'xutian-inner-hall', 3, 'star-sea'),
    ('core-ji-yin-ancestor', 'outer-sea-transport-hall', 4, 'ghost-spirit'),
)
_CROWD_SITES = (
    ('huangfeng', 'yellow-maple-terrace', 1, 'yellow-maple'),
    ('luoyun', 'luoyun-breakthrough', 2, 'luoyun'),
    ('modao', 'yan-clan-fortress', 1, 'ghost-spirit'),
    ('mulan', 'huanglong-defense', 2, 'mulan'),
    ('xinggong', 'celestial-city-watergate', 2, 'star-palace'),
)
_PROPS = (
    ('ep003-green-vial', 'shenshou-valley', 'metal', 'relic'),
    ('spirit-pouch', 'tainan-market', 'cloth', 'bag'),
    ('golden-mother-child-blades-ep011', 'yellow-maple-terrace', 'metal', 'relic'),
    ('high-grade-alchemy-furnace-ep029', 'hundred-herb-garden', 'metal', 'relic'),
    ('inscribed-gold-talisman-ep042', 'ancient-battlefield-ruins', 'cloth', 'talisman'),
    ('bamboo-cloud-swords-ep087', 'coastal-mountain-port', 'metal', 'sword_set'),
    ('wind-thunder-wings-ep132', 'spirit-abyss', 'metal', 'wind_thunder_wings'),
    ('qianyin-array-disc-ep193', 'huanglong-defense', 'metal', 'array_disc'),
    ('huangling-ding-ep194', 'huanglong-defense', 'metal', 'relic'),
    ('ep016-boxed-ward-disc', 'yellow-maple-terrace', 'metal', 'array_disc'),
    ('mist-trace-formation-flag-ep016', 'bloody-forbidden-ring', 'cloth', 'relic'),
    ('bronze-bowl-lamps-ep058', 'ancient-battlefield-ruins', 'metal', 'relic'),
    ('blue-flame-ice-lotus-ep116', 'ice-fire-trial', 'dry_wood', 'relic'),
)


def _dry_position(world, cache, x, z, offset, *, level=False):
    fallback = None
    offsets = ((0., 0.), (0., 4.), (4., 0.), (-4., 0.), (0., -4.), (8., 8.), (-8., -8.))
    if level:
        offsets = sorted(((dx, dz) for dx in range(-36, 37, 3) for dz in range(-36, 37, 3)),
                         key=lambda pair: pair[0] ** 2 + pair[1] ** 2)
    for dx, dz in offsets:
        px, pz = x + dx, z + dz
        coord = chunk_at(px, pz)
        if coord not in cache:
            cache[coord] = world.make_chunk(coord)
        chunk = cache[coord]
        height, normal = chunk.ground(px, pz)
        col = floor((px - coord[0] * CHUNK_SIZE_M) / SURFACE_CELL_M)
        row = floor((pz - coord[1] * CHUNK_SIZE_M) / SURFACE_CELL_M)
        depth = float(chunk.water_depth[row, col])
        height_gap = 0.
        if level:
            ox, oz = coord[0] * CHUNK_SIZE_M, coord[1] * CHUNK_SIZE_M
            if not (ox + .32 < px < ox + CHUNK_SIZE_M - .32 and oz + .32 < pz < oz + CHUNK_SIZE_M - .32):
                continue
            foot = [height, *(chunk.ground(px + dx, pz + dz)[0]
                              for dx, dz in ((-.32, -.32), (-.32, .32), (.32, -.32), (.32, .32)))]
            height = max(foot)
            height_gap = height - min(foot)
        position = (px, height + offset, pz)
        if depth < .1 and (height_gap < .185 if level else normal[1] >= .7):
            return position
        # 岛边若没有邻近平地，优先最浅的可用位置。
        risk = (height_gap, depth, -normal[1])
        if fallback is None or risk < fallback[0]:
            fallback = (risk, position)
    return fallback[1]


def layout(world, position, scene):
    cache = {}

    def landmark_position(name, *, entrance=False, dx=0., dz=0., level=False):
        landmark = LANDMARKS[name]
        x, z = landmark.entrance_xz if entrance else landmark.center_xz
        return _dry_position(world, cache, x + dx, z + dz, .875, level=level)

    creatures = []
    def place_actor(identity, species, site, realm, faction, index):
        x, z = LANDMARKS[site].center_xz
        x += (index % 3 - 1) * 7.
        z -= 9. + index % 4 * 6.
        marker = _dry_position(world, cache, x, z, .875)
        waypoint = _dry_position(world, cache, marker[0] + 3., marker[2] + 3., .875)
        creatures.append({'id': identity, 'species': species, 'faction': faction, 'realm': realm,
                          'position': marker, 'waypoints': [marker, waypoint], 'territory_radius': 18.,
                          'speed': 1.25, 'size': 3. if species == 'armored-pavilion-beast' else 1.})

    for index, (name, site, realm, faction) in enumerate(_CAST):
        place_actor(PREFIX + name, name, site, realm, faction, index)
    for index, (costume, site, realm, faction) in enumerate(_CROWD_SITES):
        for slot in range(2):
            variant = (world.key.seed + 7 * index + 11 * slot) % 24
            body = ('man-broad', 'man-lean', 'woman-petite', 'woman-tall')[variant // 6]
            face = ('long', 'oval', 'square')[variant // 2 % 3]
            asset = f'{body}-{costume}-{face}-{variant % 2 + 1}'
            place_actor(f'm2:crowd:{site}:{slot}', asset, site, realm, faction, index + 17 + 4 * slot)

    entities, items = [], {}
    for index, (name, site, material, kind) in enumerate(_PROPS):
        x, z = LANDMARKS[site].center_xz
        if name == 'ep003-green-vial':
            # 开局物件在神手谷玩家可行走抵达的近处。
            x, _, z = position
            x += 3.25
        else:
            x += 8. + index % 2 * 4.
            z += 4. + index % 3 * 4.
        identity = PREFIX + name
        half = .16 if name == 'ep003-green-vial' else .32
        entities.append({'id': identity, 'kind': 'container' if kind == 'bag' else 'object', 'material': material,
                         'pos': _dry_position(world, cache, x, z, half), 'half': (half,) * 3,
                         'mass': 1.8 if kind != 'bag' else .8, 'static': True})
        items[identity] = {'kind': kind}
        if kind == 'bag':
            items[identity]['capacity'] = 24.
        elif kind == 'talisman':
            items[identity]['effect'] = 'attack'

    for name, site, kind, material, half, mass in (
        ('hundred-herb-shed', 'hundred-herb-garden', 'shed', 'dry_wood', (2., 1.4, 1.65), 260.),
        ('huanglong-pillar', 'huanglong-defense', 'pillar', 'rock', (.48, 1.7, .48), 420.),
    ):
        x, z = LANDMARKS[site].center_xz
        entities.append({'id': PREFIX + name, 'kind': kind, 'material': material,
                         'pos': _dry_position(world, cache, x - 9., z - 8., half[1]), 'half': half,
                         'mass': mass, 'static': True})

    resources = dict(scene.get('resources', {}))
    resources['bottle'] = {'identity': GREEN_VIAL}
    plants = dict(resources.get('plants', {}))
    plants[PREFIX + 'hundred-herb-garden'] = {
        'position': landmark_position('hundred-herb-garden', dx=8., dz=-5.), 'growth_ticks': 2400,
    }
    resources['plants'] = plants
    ecology = dict(scene.get('ecology', {}))
    ecology['creatures'] = [*ecology.get('creatures', ()), *creatures]
    relics = dict(scene.get('relics', {}))
    core = landmark_position('xutian-inner-hall', dx=9., dz=9.)
    gates = [landmark_position(site, entrance=True, dz=7.)
             for site in ('spirit-abyss', 'ice-fire-trial', 'xutian-inner-hall')]
    end_a = landmark_position('coastal-mountain-port', entrance=True, dz=15., level=True)
    end_b = landmark_position('outer-sea-transport-hall', entrance=True, dz=15., level=True)
    permit = _dry_position(world, cache, end_a[0] + 1.4, end_a[2], .12)
    entities.append({'id': TRAVEL_PERMIT, 'pos': permit, 'kind': 'object', 'material': 'metal',
                     'half': (.17, .12, .17), 'mass': .3, 'static': True})
    relics['items'] = {**relics.get('items', {}), **items, TRAVEL_PERMIT: {'kind': 'permit'}}
    relics['formations'] = {**relics.get('formations', {}), RUIN_CORE: {
        'position': core, 'half': [2., 2., 2.], 'channels': {'physical': .65, 'spirit': .8},
        'capacity': 86_400, 'energy': 86_400, 'active': True, 'feedback': 0.000035,
    }}
    relics['ruins'] = {**relics.get('ruins', {}), RUIN: {'gates': gates, 'inner_formation': RUIN_CORE, 'tripod': TRIPOD}}
    a, b = SEA_PORTALS
    relics['portals'] = {**relics.get('portals', {}),
                        a: {'position': end_a, 'destination': b, 'permit': TRAVEL_PERMIT, 'cost': 12.},
                        b: {'position': end_b, 'destination': a, 'permit': TRAVEL_PERMIT, 'cost': 12.}}
    society = dict(scene['society'])
    society['windows'] = {'xutian': {'opens': 20 * TICK_RATE, 'closes': 620 * TICK_RATE, 'period': DAY_TICKS},
                          **society.get('windows', {})}
    return {**scene, 'ecology': ecology, 'relics': relics, 'resources': resources, 'society': society}, entities


def opening_events(world, records):
    if world.tick or world.cultivation_runtime is None:
        return ()
    components = world.cultivation_runtime.components
    resources = components.get('resources')
    if resources is None or resources.bottle is None or resources.bottle.identity != GREEN_VIAL:
        return ()

    def register(identity, kind, entity):
        x, _, z = entity.pos
        return {'event_id': 'runtime:story:' + identity, 'kind': 'spawn_' + kind,
                'identity': identity, 'region': chunk_at(x, z)}

    items = components['relics'].items.keys()
    groups = (world.entities, *(entry.entities for entry in records.offscreen.values()))
    return [register('m2:player', 'creature', world.entities['player']), *(
        register(key, 'item', entity) for group in groups for key, entity in group.items()
        if key in items and key.startswith(PREFIX)
    )]


def enabled(scene):
    relics = scene.components.get('relics') if scene is not None else None
    return relics is not None and RUIN in relics.ruins and all(key in relics.portals for key in SEA_PORTALS)


def interactions(world, ledger):
    scene = world.cultivation_runtime
    if not enabled(scene):
        return []
    relics = scene.components['relics']
    player = world.entities['player']
    options = []

    def offer(position, radius, label, *, domain='relics', **action):
        distance = dist(player.pos, position)
        if distance <= radius:
            if domain == 'relics':
                action['actor'] = 'm2:player'
            options.append({'label': label, 'position': position, 'distance_m': distance,
                            'domain': domain, 'action': action})

    for portal, label in zip(SEA_PORTALS, ('传送至外海', '传送至魁星岛'), strict=True):
        offer(relics.portals[portal]['position'], 1.5, label, kind='teleport', portal=portal,
              event_id=f'story:portal:{world.tick + 1}')
    ruin = relics.ruins[RUIN]
    completed = ruin['progress'].get('m2:player', 0)
    if completed < len(ruin['gates']):
        name = ('通过灵渊关', '通过冰火道', '通过内殿门')[completed]
        offer(ruin['gates'][completed], 1., name, kind='pass_ruin_gate', ruin=RUIN, gate=completed + 1)
    else:
        core = relics.formations[RUIN_CORE]
        if core['broken']:
            if ledger.inspect(TRIPOD, world.tick) is None:
                offer(core['position'], 1., '启出虚天鼎', kind='claim_ruin', ruin=RUIN)
        else:
            offer(core['position'], 3., '破开内殿阵眼', kind='break_formation', formation=RUIN_CORE)
    resources = scene.components.get('resources')
    garden = PREFIX + 'hundred-herb-garden'
    plant = resources.plants.get(garden) if resources is not None else None
    if plant is not None and plant.regrow_at is None:
        target = plant.identity(garden)
        if plant.progress == 1.:
            offer(plant.position, 2., '采收灵草', domain='resources', kind='harvest_herb', target=target)
        elif (bottle := resources.bottle) is not None and bottle.drops and bottle.held(ledger, world.tick):
            offer(plant.position, 2., '用绿液催熟灵草', domain='resources', kind='apply_green_liquid', target=target)
    return sorted(options, key=lambda option: option['distance_m'])
