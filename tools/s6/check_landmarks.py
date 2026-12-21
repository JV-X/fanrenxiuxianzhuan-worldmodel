"""通过正式剧情初始化检查地标网格、落点和直线通行情况。"""
import argparse
from collections import Counter
import json
import os
from pathlib import Path

from worldmodel.chunks.m2_geography import LANDMARKS
from worldmodel.ml.m2_backends import candidate_service
from worldmodel.sim.landmark_collision import BODY, _triangles


def inspect(service, mesh):
    counts = Counter()
    for name, triangles in _triangles(mesh):
        counts[name] += len(triangles)
    service.handle(dict(op='start', seed=4611686020453509204, ruleset='m2',
                        s5_campaign=True, active_radius=1))
    sim = service._simulator
    world = sim.world
    collision = world.landmarks
    sites, overlaps = {}, []

    def check(name, pos, half=BODY):
        if collision.sweep(pos, pos, half) < 1:
            overlaps.append({'name': name, 'position': list(pos)})

    def standing(x, z):
        return x, collision.height(x, z) + BODY[1], z

    for name, site in LANDMARKS.items():
        start = standing(*site.entrance_xz)
        end = standing(*site.center_xz)
        check(name + '/入口', start)
        check(name + '/中心', end)
        sites[name] = {'triangles': counts[name], 'entrance': start, 'center': end,
                       'direct_clear_fraction': collision.sweep(start, end)}
    for group in (world.entities, *sim.campaign_placements.values()):
        for entity in group.values():
            if entity.id.startswith('m2:story:'):
                check(entity.id, entity.pos, entity.half)
    components = world.cultivation_runtime.components
    actors = {}
    for actor in components['ecology'].creatures.values():
        if actor.id.startswith(('m2:story:', 'm2:crowd:')):
            check(actor.id, actor.position)
            actors[actor.id] = actor.position
    portals = components['relics'].portals
    for name, ruin in components['relics'].ruins.items():
        for i, gate in enumerate(ruin['gates'], 1):
            check(f'{name}/关卡{i}', gate)
        check(name + '/阵眼', components['relics'].formations[ruin['inner_formation']]['position'])
    for name, portal in portals.items():
        check(name, portal['position'])
    check('灵草', components['resources'].plants['m2:story:hundred-herb-garden'].position)
    missing = [name for name in sites if not counts[name]]
    return {'passed': not overlaps and len(counts) == 15 and len(portals) == 2
            and missing == ['ancient-battlefield-ruins'], 'sites': sites, 'actors': actors,
            'without_mesh': missing, 'overlaps': overlaps, 'triangles': sum(counts.values())}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mesh', type=Path)
    parser.add_argument('weights')
    args = parser.parse_args()
    os.environ['S6_LANDMARKS'] = str(args.mesh.resolve())
    service, _ = candidate_service(args.weights)
    try:
        result = inspect(service, args.mesh)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        raise SystemExit(int(not result['passed']))
    finally:
        service.close()
