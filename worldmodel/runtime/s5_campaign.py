"""把正式修仙开局中的独有角色和物件放在地标附近的实际地面。"""

from dataclasses import fields
from math import dist, floor, fsum

from worldmodel.chunks.m2_geography import LANDMARKS
from worldmodel.schema.units import CHUNK_SIZE_M, DAY_TICKS, SURFACE_CELL_M, TICK_RATE, chunk_at
from worldmodel.sim.m2_relics import Relics, _volume, _place_cargo
from worldmodel.sim.m2_item_custody import pickup
from worldmodel.sim.m2_society import Society


PREFIX = 'm2:story:'
PACK = 'm2:player-pack'
PACK_CAPACITY = 4.
GREEN_VIAL = PREFIX + 'ep003-green-vial'
RUIN = PREFIX + 'xutian'
RUIN_CORE = PREFIX + 'xutian-core'
TRIPOD = PREFIX + 'xutian-tripod-ep116'
TRAVEL_PERMIT = PREFIX + 'outer-sea-permit'
SWORD_SET = PREFIX + 'bamboo-cloud-swords-ep087'
PRACTICE_POST = PREFIX + 'yellow-maple-practice-post'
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
_BATTLE_SITES = (
    ('ancient-battlefield-ruins', 'm2:demonic-vanguard', 'm2:seven-sects-guard'),
    ('huanglong-defense', 'm2:mulan-vanguard', 'm2:qianyin-array-eye'),
)
_BATTLE_ACTORS = tuple(key for _, attacker, defender in _BATTLE_SITES for key in (attacker, defender))
_EQUIPMENT = {
    PREFIX + 'golden-mother-child-blades-ep011': '祭起金蚨子母刃',
    SWORD_SET: '祭起青竹蜂云剑',
    PREFIX + 'wind-thunder-wings-ep132': '祭起风雷翅',
}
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
        beast = species == 'armored-pavilion-beast'
        if beast:
            seam, _ = LANDMARKS[site].center_xz
            marker = _dry_position(world, cache, seam - 3., z, .875)
            waypoint = _dry_position(world, cache, seam + 8., z, .875)
        else:
            marker = _dry_position(world, cache, x, z, .875)
            waypoint = _dry_position(world, cache, marker[0] + 3., marker[2] + 3., .875)
        creatures.append({'id': identity, 'species': species, 'faction': faction, 'realm': realm,
                          'position': marker, 'waypoints': [marker, waypoint], 'territory_radius': 18.,
                          'speed': 2.8 if beast else 1.25, 'size': 3. if beast else 1.})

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
    x, z = LANDMARKS['yellow-maple-terrace'].center_xz
    entities.append({'id': PRACTICE_POST, 'kind': 'crate', 'material': 'dry_wood',
                     'pos': _dry_position(world, cache, x + 7., z + 4., .85),
                     'half': (.42, .85, .42), 'mass': 44., 'static': True})
    for site, attacker, defender in _BATTLE_SITES:
        for identity, dx in ((attacker, -6.), (defender, 7.)):
            array_eye = identity == 'm2:qianyin-array-eye'
            half = (.42, .875, .42) if not array_eye else (.7, .52, .7)
            x, z = LANDMARKS[site].center_xz
            entities.append({'id': identity, 'kind': 'object' if array_eye else 'character',
                             'material': 'rock' if array_eye else 'flesh', 'half': half,
                             'pos': _dry_position(world, cache, x + dx, z + 2., half[1]),
                             'mass': 225. if array_eye else 67., 'static': True})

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
    relics['items'].update({f'{SWORD_SET}:blade:{index:02d}': {'kind': 'sword', 'set': SWORD_SET}
                            for index in range(1, 73)})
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


def opening_events(world, records, placements):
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
    groups = (world.entities, *(entry.entities for entry in records.offscreen.values()), *placements.values())
    return [register('m2:player', 'creature', world.entities['player']), *(
        register(key, 'item', entity) for group in groups for key, entity in group.items()
        if key in items and key.startswith(PREFIX)
    ), *(
        register(key, 'creature', entity) for group in groups for key, entity in group.items() if key in _BATTLE_ACTORS
    )]


def unvisited_legacy_placements(world, records):
    """旧版把未见过的陈设存为第零步离场，只有无实际历史时可迁移。"""
    from worldmodel.sim.timeskip_ref import _action_applies

    authored = {*_BATTLE_ACTORS, TRAVEL_PERMIT, PRACTICE_POST, PREFIX + 'hundred-herb-shed',
                PREFIX + 'huanglong-pillar', *(PREFIX + name for name, *_ in _PROPS)}
    placements = {}
    changed = records.influenced_regions | records.terrain_deltas.keys()
    for coord, saved in records.offscreen.items():
        if (saved.tick != 0 or saved.chunk is not None or saved.local_weather is not None or not saved.streamed
                or saved.removed_generated or coord in changed or saved.entities.keys() & records.entity_deltas.keys()
                or (world.sea_weather is not None and world.sea_weather.intersects(coord))):
            continue
        original = saved.entities.keys() - saved.unmodified_generated
        if (not original or not original <= authored
                or any(not obj.static or obj.burning or obj.container_id or obj.attached_to for obj in saved.entities.values())
                or any(_action_applies(action, {coord}, saved.entities)
                       for actions in records.actions_by_tick.values() for action in actions)):
            continue
        placements[coord] = {key: saved.entities[key] for key in original}
    return placements


def enabled(scene):
    relics = scene.components.get('relics') if scene is not None else None
    return relics is not None and RUIN in relics.ruins and all(key in relics.portals for key in SEA_PORTALS)


def bind(scene):
    if not enabled(scene):
        return
    relics = scene.components['relics']
    scene.components['relics'] = CampaignRelics(**{field.name: getattr(relics, field.name) for field in fields(relics)})
    society = scene.components.get('society')
    if society is not None:
        campaign = CampaignSociety(society.actors, society.relations, society.windows, society.state)
        campaign.sense_signals = society.sense_signals
        scene.components['society'] = campaign


class CampaignSociety(Society):
    def advance(self, world, ledger):
        events = []
        for identity in _BATTLE_ACTORS:
            entity = world.entities.get(identity)
            if entity is None:
                continue
            state = ledger.inspect(identity, world.tick)
            if state is None or not state.get('alive'):
                continue
            x, _, z = entity.pos
            region = chunk_at(x, z)
            if state['region'] != region:
                events.append({'kind': 'move_creature', 'identity': identity, 'region': region,
                               'event_id': f'story:battle-move:{identity}:{world.tick}'})
            if entity.health <= 0. or entity.integrity <= 0.:
                events.append({'kind': 'kill_creature', 'identity': identity,
                               'event_id': f'story:battle-fall:{identity}'})
        if events:
            ledger.commit(world.tick, ledger.prepare(world.tick, events))
        return super().advance(world, ledger)


class CampaignRelics(Relics):
    """普通剧情拾取法宝后可祭起。考卷与旧档仍用原有结算和实体字段。"""

    __slots__ = ()

    def _store_item(self, world, ledger, owner, actor, *, container, item):
        if container != PACK:
            return super()._store_item(world, ledger, owner, actor, container=container, item=item)
        obj = world.entities.get(item)
        if (owner != 'm2:player' or not item.startswith(PREFIX) or obj is None or obj.integrity <= 0
                or obj.kind not in ('object', 'container') or obj.container_id or obj.attached_to not in (None, actor.id)
                or obj.mass > 50 or item not in self.items or ledger.inspect(item, world.tick) is None):
            return {'applied': False, 'reason': '该物品不能直接收纳'}
        used = fsum(_volume(e) for e in world.entities.values() if e.container_id == actor.id)
        if used + _volume(obj) > PACK_CAPACITY:
            return {'applied': False, 'reason': '储物袋已满'}
        barriers = getattr(world, 'landmarks', None)
        if barriers and barriers.sweep(actor.pos, obj.pos, (.01, .01, .01)) < 1.:
            return {'applied': False, 'reason': '物品被遮挡'}
        if not pickup(world, ledger, obj, actor, 'pack'):
            return {'applied': False, 'reason': '请靠近可拾取的物品'}
        self._put_in_pack(world, actor, obj)
        return {'applied': True, 'item': item, 'occupied': used + _volume(obj)}

    def _put_in_pack(self, world, actor, obj):
        self.stored[obj.id] = obj.solid
        _place_cargo(world, obj, actor.pos, actor)
        obj.container_id, obj.attached_to, obj.support_parent = actor.id, None, None
        obj.solid = obj.static = False

    def _retrieve_item(self, world, ledger, owner, actor, *, container, item):
        if container != PACK:
            return super()._retrieve_item(world, ledger, owner, actor, container=container, item=item)
        obj = world.entities.get(item)
        if (owner != 'm2:player' or obj is None or obj.container_id != actor.id
                or not self._owned_item(world, ledger, item, owner)):
            return {'applied': False, 'reason': '储物袋中没有该物品'}
        if any(e.attached_to == actor.id for e in world.entities.values()):
            return {'applied': False, 'reason': '请先收起手中的物品或法宝'}
        obj.container_id, obj.attached_to = None, actor.id
        obj.solid = self.stored.pop(item, True)
        _place_cargo(world, obj, (actor.pos[0]+actor.half[0]+obj.half[0]+.01, *actor.pos[1:]), actor)
        return {'applied': True, 'item': item}

    def _equip_relic(self, world, ledger, owner, actor, *, item, landing_entities):
        if item not in _EQUIPMENT:
            return super()._equip_relic(world, ledger, owner, actor, item=item, landing_entities=landing_entities)
        entity = world.entities.get(item)
        packed = entity is not None and entity.container_id == actor.id and item in self.stored
        if packed:
            entity.container_id = None
            entity.solid = self.stored[item]
        carrying = entity is not None and entity.kind == 'object' and entity.attached_to == actor.id
        batch = self._blade_batch(world, ledger, owner, actor) if item == SWORD_SET and (carrying or packed) else None
        if carrying:
            entity.attached_to = None
        try:
            result = super()._equip_relic(world, ledger, owner, actor, item=item, landing_entities=landing_entities)
        finally:
            if carrying and entity.attached_to is None:
                entity.attached_to = actor.id
            if packed and entity.attached_to is None:
                entity.container_id, entity.solid = actor.id, False
        if result['applied']:
            self.stored.pop(item, None)
            world.entities[item].kind = self.items[item]['kind']
            if batch is not None:
                ledger.commit(world.tick, batch)
        return result

    def _blade_batch(self, world, ledger, owner, actor):
        if self._owned_item(world, ledger, SWORD_SET, owner) is None:
            return None
        region = chunk_at(actor.pos[0], actor.pos[2])
        events = []
        for identity, blade in self.items.items():
            if (not identity.startswith(SWORD_SET + ':blade:') or blade.get('set') != SWORD_SET
                    or blade['projection'] or ledger.inspect(identity, world.tick) is not None):
                continue
            events.extend((
                {'kind': 'spawn_item', 'event_id': f'relic:unbox:{identity}', 'identity': identity, 'region': region},
                {'kind': 'transfer_item', 'event_id': f'relic:collect:{identity}', 'identity': identity, 'holder': owner},
            ))
        return ledger.prepare(world.tick, events) if events else None

    def _form_sword_array(self, world, ledger, owner, actor, *, item):
        entity = world.entities.get(item)
        if item == SWORD_SET and entity is not None and entity.kind != 'sword_set':
            return {'applied': False, 'reason': '剑阵要求祭起整套法宝'}
        return super()._form_sword_array(world, ledger, owner, actor, item=item)

    def _burst_wings(self, world, ledger, owner, actor, *, item, direction, landing_entities=None):
        from math import hypot
        from worldmodel.sim.m2_wings import BURST_DISTANCE

        barriers = getattr(world, 'landmarks', None)
        length = hypot(*direction)
        if barriers and length:
            end = tuple(p + d / length * BURST_DISTANCE for p, d in zip(actor.pos, direction))
            if barriers.sweep(actor.pos, end, actor.half) < 1.:
                return {'applied': False, 'reason': '风雷翅前方有地标阻挡'}
        return super()._burst_wings(world, ledger, owner, actor, item=item, direction=direction,
                                    landing_entities=landing_entities)

    def _detach_relic(self, world, ledger, owner, actor, *, item):
        entity = world.entities.get(item)
        to_pack = (owner == 'm2:player' and item in _EQUIPMENT and entity is not None
                   and entity.attached_to == actor.id and entity.integrity > 0)
        if to_pack:
            used = fsum(_volume(e) for e in world.entities.values() if e.container_id == actor.id)
            if used + _volume(entity) > PACK_CAPACITY:
                return {'applied': False, 'reason': '储物袋已满，法宝仍在祭用中'}
        result = super()._detach_relic(world, ledger, owner, actor, item=item)
        if result['applied']:
            reset_equipment(world.entities[item], self)
            if to_pack:
                self._put_in_pack(world, actor, entity)
        return result


def reset_equipment(entity, relics):
    if entity.id in _EQUIPMENT and isinstance(relics, CampaignRelics):
        entity.kind = 'object'
        if entity.id == SWORD_SET:
            relics.items[SWORD_SET]['array_active'] = False


def tripod_state(world, ledger):
    core = world.cultivation_runtime.components['relics'].formations[RUIN_CORE]
    item = ledger.inspect(TRIPOD, world.tick)
    return {'position': core['position'], 'unsealed': core['broken'], 'claimed': item is not None,
            'owned': item is not None and item.get('holder') == 'm2:player'}


def garden_state(world, ledger):
    resources = world.cultivation_runtime.components.get('resources')
    garden = PREFIX + 'hundred-herb-garden'
    plant = resources.plants.get(garden) if resources else None
    if plant is None:
        return None
    bottle = resources.bottle
    held = bottle is not None and bottle.held(ledger, world.tick)
    return {'position': plant.position, 'progress': plant.progress, 'regrow_at': plant.regrow_at,
            'generation': plant.generation, 'harvested': resources.inventory.get(plant.item, 0),
            'charge': bottle.charge if held else None, 'drops': bottle.drops if held else 0}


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
    for identity, label in _EQUIPMENT.items():
        entity, spec = world.entities.get(identity), relics.items.get(identity)
        if entity is None or 'player' not in (entity.attached_to, entity.container_id) or spec is None:
            continue
        if entity.kind == 'object':
            offer(player.pos, 0., label, kind='equip_relic', item=identity)
        elif identity == SWORD_SET and entity.kind == 'sword_set' and not spec['array_active']:
            offer(player.pos, 0., '展开大庚剑阵', kind='form_sword_array', item=identity)
        if entity.kind == 'wind_thunder_wings' and player.stance in ('airborne', 'flying'):
            offer(player.pos, 0., '风雷翅冲刺', kind='burst_wings', item=identity, direction=[0., 0., 1.])
        if entity.kind != 'object':
            name = '大庚剑阵' if identity == SWORD_SET and spec['array_active'] else label.removeprefix('祭起')
            offer(player.pos, 0., '收回' + name, kind='detach_relic', item=identity)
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
