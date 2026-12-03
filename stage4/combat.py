"""为 F 早期实验生成可由参考模拟器重放的剑气案例。"""

from math import cos, dist, pi, sin
from random import Random

from stage2.layouts import generate_layout, height_at, region_at, validate_layout
from stage2.simulator import TICK_RATE, run


_SPLITS = {"train": 0, "dev": 1, "demo": 2}
_SEED_BLOCK = 1 << 48
_DRY_WORLD = {"rain": 0.0, "recent_rain": False, "wet_pines": False}
_PLAYER = "han-li"
_FOX = "fox-1"
_PINE = "pine-1"


def _horizontal_distance_squared(left, right):
    return (left[0] - right[0]) ** 2 + (left[2] - right[2]) ** 2


def _retreat_point(initial, position):
    terrain = initial["terrain"]
    west, north = terrain["origin_xz"]
    spacing = terrain["spacing"]
    east = west + (len(terrain["heights"][0]) - 1) * spacing
    south = north + (len(terrain["heights"]) - 1) * spacing
    x, _, z = max(([x, 0, z] for x in (west, east) for z in (north, south)),
                  key=lambda corner: _horizontal_distance_squared(position, corner))
    return [x, height_at(initial, (x, 0, z)) + 0.55, z]


def _site(initial, pine, angle, pine_spacing, sword_distance, clearance, gap):
    x, _, z = pine
    bearing = cos(angle), sin(angle)
    fire_distance = pine_spacing + sword_distance
    fx, fz = x + fire_distance * bearing[0], z + fire_distance * bearing[1]
    px, pz = x + pine_spacing * bearing[0], z + pine_spacing * bearing[1]
    fy = height_at(initial, (fx, 0, fz)) + clearance
    fire_y = pine[1] + 1.10
    beam_y = fire_y + pine_spacing / fire_distance * (fy + 0.45 - fire_y)
    py = max(height_at(initial, (px, 0, pz)) + 1.05, beam_y + gap)
    return [px, py, pz], [fx, fy, fz], bearing


def _place(initial, entity_id, position):
    initial["entities"][entity_id].update(position=position, region=region_at(initial, position))


def _cast(tick, effort, aim):
    return {"tick": tick, "kind": "cast", "spell": "sword_qi", "target": _FOX, "effort": effort, "aim": aim}


def _aim(fox, bearing, offset):
    return [fox[0] - offset * bearing[1], fox[1] + 0.15, fox[2] + offset * bearing[0]]


def _spell_outcome(initial, action):
    result = run(initial, [action], action["tick"], keep_ticks={0})
    return next(event for event in result["events"] if event["kind"] in {"spell_hit", "spell_miss"})


def _fire_reaches_both(initial):
    result = run(initial, [], 60, keep_ticks={60})
    entities = result["snapshots"][-1]["entities"]
    return entities[_PLAYER]["fire_exposure"] > 0 and entities[_PINE]["fire_exposure"] > 0


def _case(family, case_seed, rng, phase, train, include_miss):
    initial = generate_layout(family, case_seed, _DRY_WORLD)
    entities = initial["entities"]
    pine = entities[_PINE]["position"]
    radius = rng.uniform(1.15, 1.48)
    angle = rng.uniform(0, 2 * pi)
    pine_spacing = rng.uniform(2.8, 4.6)
    sword_distance = rng.uniform(4.8, 12.7) if train else rng.uniform(5.7, 10.2)
    clearance = rng.uniform(0.55, 2.1) if train else rng.uniform(0.55, 1.5)
    gap = radius * rng.uniform(0.51, 0.72)
    casting = phase == "casting"
    if train:
        tick = rng.randint(4, 24)
        light, heavy = rng.uniform(0.28, 0.53), rng.uniform(0.55, 1.0)
    else:
        tick = rng.randint(24, 34) if casting else rng.randint(10, 24)
        light, heavy = 0.40, 0.95
    age = rng.randint(0, 13 if casting else 28 - tick)
    aim_offset = rng.uniform(-0.42, 0.42) if train else rng.uniform(-0.25, 0.25)
    miss_offset = rng.choice((-1, 1)) * rng.uniform(0.68, 2.0)
    fire_effort = rng.uniform(0.98, 1.30)
    fire_duration = rng.randint(108, 135)
    player_injury = rng.uniform(0.0, 0.12)
    fox_injury = rng.uniform(0.0, 0.48) if train else rng.uniform(0.02, 0.32)
    entities[_PINE]["moisture"] = rng.uniform(0.07, 0.21)
    entities[_PLAYER]["injury"] = player_injury
    entities[_FOX].update(phase=phase, phase_tick=age, injury=fox_injury, fire_radius=radius,
                          fire_effort=fire_effort, fire_duration_ticks=fire_duration)
    movable = {_PLAYER, _FOX}
    others = [entity["position"] for key, entity in entities.items() if key not in movable]
    for key in ("fox-2", "crow-1", "crow-2"):
        entities[key].update(fire_effort=0.0, fire_reach=0.0)

    for index in range(16):
        player, fox, bearing = _site(initial, pine, angle + index * pi / 8, pine_spacing, sword_distance,
                                     clearance, gap)
        if any(region_at(initial, point) != "pine_valley" for point in (player, fox)):
            continue
        if any(_horizontal_distance_squared(player, point) < 1.05 ** 2 or dist(fox, point) < 1.0 for point in others):
            continue
        _place(initial, _PLAYER, player)
        _place(initial, _FOX, fox)
        fire_aim = [pine[0], pine[1] + 1.10, pine[2]]
        fire_origin = [fox[0], fox[1] + 0.45, fox[2]]
        entities[_FOX].update(fire_aim=fire_aim, fire_reach=dist(fire_origin, fire_aim) + 1.2,
                              patrol_points=[_retreat_point(initial, fox)])

        aim = _aim(fox, bearing, aim_offset)
        branches = {"stop": [], "light": [_cast(tick, light, aim)], "heavy": [_cast(tick, heavy, aim.copy())]}
        hit = _spell_outcome(initial, branches["light"][0])
        if hit["kind"] != "spell_hit" or hit["details"]["target"] != _FOX:
            continue
        if train or include_miss:
            miss = _cast(tick, light, _aim(fox, bearing, miss_offset))
            if _spell_outcome(initial, miss)["kind"] != "spell_miss":
                continue
            branches["miss"] = [miss]
        if not train and not _fire_reaches_both(initial):
            continue
        if not validate_layout(initial, _DRY_WORLD):
            return initial, branches
    return None


def combat_cases(split, count, seed, *, include_miss=False):
    """按用途生成独立初态，每个初态的分支共用十世界秒。"""
    if split not in _SPLITS:
        raise ValueError(f"未知剑气案例用途：{split!r}")
    if type(count) is not int or count < 0:
        raise ValueError("剑气案例数量须为非负整数")

    family = f"stage4-combat-{split}"
    for index in range(count):
        case_id = f"{family}-{seed}-{index:04d}"
        rng = Random(case_id)
        phase = "casting" if index % 2 == 0 else "charging"
        for _ in range(32):
            case_seed = _SPLITS[split] * _SEED_BLOCK + rng.randrange(_SEED_BLOCK)
            case = _case(family, case_seed, rng, phase, train=split == "train", include_miss=include_miss)
            if case is not None:
                initial, branches = case
                yield {"id": case_id, "initial": initial, "branches": branches, "duration_ticks": 10 * TICK_RATE}
                break
        else:
            raise ValueError(f"无法生成可重放的剑气案例：{case_id}")
