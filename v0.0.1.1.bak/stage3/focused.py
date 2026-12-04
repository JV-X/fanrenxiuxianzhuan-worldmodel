"""独立补采较难的初态约束，供 G 训练和调参使用。"""

from hashlib import blake2b
from itertools import product
from random import Random

from stage2.layouts import DIRECTIONS, generate_layout, validate_layout
from stage3.data import REGIONS, Sample

_GROUPS = (
    ("bank_same", "stream_bank", "same"),
    ("bank_opposite", "stream_bank", "opposite"),
    ("ridge_front", "behind_ridge", False),
    ("ridge_behind", "behind_ridge", True),
    ("together", "together", True),
    ("apart", "together", False),
    ("entering_valley", "entering_valley", True),
    ("away_from_valley", "entering_valley", False),
)
_SPLIT_SEEDS = {"train": 1 << 62, "dev": (1 << 62) + (1 << 61)}
_SEEDS_PER_RUN = 1 << 29
_MAX_ATTEMPTS = 64


def focus_group(conditions):
    """按定向样本的显式条件返回分组，用于汇总验证结果。"""
    entities = conditions.get("entities", {})
    for name, field, value in _GROUPS:
        if field in ("stream_bank", "behind_ridge"):
            if any(fields.get(field) == value for fields in entities.values()):
                return name
        elif conditions.get(field) == value:
            return name
    return None


def _factor_combinations(rng):
    groups = list(_GROUPS)
    pending = {group: [] for group in groups}
    while True:
        rng.shuffle(groups)
        for group in groups:
            variants = pending[group]
            if not variants:
                variants.extend(product(REGIONS, DIRECTIONS))
                rng.shuffle(variants)
            spawn, ridge = variants.pop()
            yield group, spawn, ridge


def _rain_strength(rng):
    if rng.random() < 0.35:
        return 0.0
    return round(rng.uniform(0.05, 1.0), 2)


def _weather_conditions(rng):
    if rng.randrange(5) == 0:
        rain = _rain_strength(rng)
        regional = dict.fromkeys(REGIONS, rain)
    else:
        regions = rng.sample(REGIONS, rng.choice((1, 2, 3, 3)))
        rain = regional = {region: _rain_strength(rng) for region in regions}
    recent = {region: intensity > 0 or bool(rng.getrandbits(1)) for region, intensity in regional.items()}
    return {"rain": rain, "recent_rain": recent}


def _conditions(rng, field, value, spawn, ridge):
    result = {
        "spawn_region": spawn,
        "ridge_side": ridge,
        "stream_direction": rng.choice(tuple(DIRECTIONS)),
        **_weather_conditions(rng),
    }
    if field == "stream_bank":
        target = rng.choice(("zi-ling", "zi-ling", "nangong-wan", "mo-jiao"))
        result["entities"] = {target: {field: value}}
    elif field == "behind_ridge":
        targets = rng.choice((("nangong-wan", "mo-jiao"), ("nangong-wan", "mo-jiao"),
                              ("nangong-wan",), ("mo-jiao",), ("zi-ling",)))
        result["entities"] = {target: {field: value} for target in targets}
    else:
        result[field] = value
        if field == "entering_valley":
            result["spawn_speed"] = round(rng.uniform(5, 23), 1)
    return result


def focused_samples(count, seed, *, split):
    """生成定版补采的第 0 帧，按组均衡并以高位种子隔离数据来源。"""
    if split not in _SPLIT_SEEDS:
        raise ValueError("定向补采集合只能是 train 或 dev")
    if not 0 <= count <= _SEEDS_PER_RUN // _MAX_ATTEMPTS:
        raise ValueError("定向补采数超出种子空间")
    run = int.from_bytes(blake2b(str(seed).encode(), digest_size=4).digest(), "big")
    start = _SPLIT_SEEDS[split] + run * _SEEDS_PER_RUN
    rng = Random(f"genesis-focused:{split}:{seed}")
    factors = _factor_combinations(rng)
    for index in range(count):
        (_, field, value), spawn, ridge = next(factors)
        conditions = _conditions(rng, field, value, spawn, ridge)
        family = f"genesis-focused-{split}-{seed}-{index}"
        # 反转参考进谷速度，使反向入场与世界方位无关。
        reverse = field == "entering_valley" and value is False
        reference = {**conditions, "entering_valley": True} if reverse else conditions
        for attempt in range(_MAX_ATTEMPTS):
            world = generate_layout(family, start + index * _MAX_ATTEMPTS + attempt, reference)
            if reverse:
                player = world["entities"]["han-li"]
                for vector in ("velocity", "direction"):
                    player[vector] = [-component for component in player[vector]]
            errors = validate_layout(world, conditions)
            if not errors:
                yield Sample(world, conditions)
                break
        else:
            raise ValueError(f"布局族 {family} 在 {_MAX_ATTEMPTS} 次内没有生成合法定向初态：{'、'.join(errors)}")
