"""从独立运动工况读取参考标签，并训练阶段 B 的稀疏专家。"""

import argparse
import json
from dataclasses import dataclass
from math import cos, hypot, pi, sin
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter_ns

import numpy as np

from worldmodel.exams.leakage import audit_against_frozen
from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.ml.datasets import fit_normalizer
from worldmodel.ml.model_stage_b import CHANNELS, EXPERTS, MODEL_FORMAT, StageB, area_scale, decode, features
from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.protocol import StepContext
from worldmodel.schema.world_state import Entity, Surface, WorldKey, WorldState
from worldmodel.sim import stage_b_physics as physics

CONDITIONS = ("dry", "rain", "ice", "gust", "pool", "current")
SURFACES = ("soil", "rock", "sand", "grass")
MATERIALS_USED = ("dry_wood", "live_wood", "metal", "rock", "cloth", "flesh")


@dataclass(frozen=True, slots=True)
class Bench:
    features: np.ndarray
    targets: np.ndarray
    mask: np.ndarray
    conditions: tuple[str, ...]


def _range(rng, lo, hi):
    return float(lo + rng.random() * (hi - lo))


def _sample(rng, index, development):
    condition = CONDITIONS[index % len(CONDITIONS)]
    facing = _range(rng, .12, pi * 2 - .12) if development else _range(rng, 0., pi * 2)
    shape = tuple(float(value) for value in rng.uniform(.18, .95, size=3))
    if index % 5 == 0:
        short, long = _range(rng, .008, .17), _range(rng, .3, 1.8)
        lengths = (short, long, _range(rng, .18, 2.3))
        shape = tuple(rng.permutation(lengths))
    elif index % 5 == 1:
        short = _range(rng, .018, .27)
        shape = tuple(rng.permutation((short, short, _range(rng, .25, 1.4))))
    elif index % 9 == 0:
        shape = (.35, .9, .35)
    elif index % 13 == 0:
        shape = (.5, .5, .5)
    material = MATERIALS_USED[(index // len(CONDITIONS)) % len(MATERIALS_USED)]
    material_density = MATERIALS[material].density
    density_spread = float(np.exp(_range(rng, -3.5, 1.5)))
    mass = max(.08, density_spread * material_density * 8. * np.prod(shape))
    if index % 7 == 0:
        mass = float(np.exp(_range(rng, 1.4, 5.3)))
    effective_mass = mass * (1. + (_range(rng, 0., .8) if index % 4 == 0 else 0.))
    kind = "player" if material == "flesh" and index % 2 else "object"

    wetness = _range(rng, .1, 1.) if condition in ("rain", "ice", "pool", "current") else _range(rng, 0., .1)
    ice = _range(rng, .008, .10) if condition == "ice" else 0.
    angle = _range(rng, 0., .95)
    if index % 5 == 0:
        angle = 0.
    normal = (sin(angle) * cos(facing), cos(angle), sin(angle) * sin(facing))
    velocity = (_range(rng, -12., 12.), _range(rng, -6., 6.), _range(rng, -12., 12.))
    if index % 6 == 0:
        velocity = (0., 0., 0.)
    elif index % 7 == 0:
        velocity = (_range(rng, -145., 145.), _range(rng, -55., 55.), _range(rng, -145., 145.))
    elif index % 7 == 1:
        velocity = (0., _range(rng, -65., -14.), 0.)
    wind_speed = _range(rng, 12., 52.) if condition == "gust" else _range(rng, 0., 27.)
    wind = (wind_speed * cos(facing), _range(rng, -4., 4.), wind_speed * sin(facing))
    if index % 11 == 0:
        wind = (0., 0., 0.)
    depth = _range(rng, .07, 7.) if condition in ("ice", "pool", "current") else 0.
    flow_speed = _range(rng, .2, 21.) if condition == "current" else 0.
    surface = Surface(0., normal, depth, (flow_speed * cos(facing), flow_speed * sin(facing)),
                      ice, wetness, rng.choice(SURFACES))
    height = shape[1] if not depth else _range(rng, shape[1] * .3, depth + 1.3 * shape[1])
    entity = Entity("sample", material, (0., height, 0.), kind=kind,
                    half=shape, mass=mass, vel=velocity)
    immersion = physics._immersion(entity, surface)
    # 用一个惯性较大的同形物体向老师询问阻力，避免积分器动作上限截掉标签。
    air_probe_mass = effective_mass + 2000. * area_scale(entity)
    air = physics._air_acceleration(entity, wind, air_probe_mass)
    speed = hypot(*(w - v for w, v in zip(wind, entity.vel, strict=True)))
    aerodynamic = hypot(*air) * air_probe_mass / (speed**2 * area_scale(entity)) if speed else 0.
    buoyancy, water_drag, flow_fraction = (0., 0., 0.)
    if immersion > 0.:
        lift, drag, flow_fraction = physics._water_coefficients(entity, surface, effective_mass, immersion)
        buoyancy, water_drag = lift / immersion, drag / immersion
    targets = physics._friction(entity, surface), aerodynamic, buoyancy, water_drag, flow_fraction
    mask = True, speed > 0., immersion > 0., immersion > 0., immersion > 0.
    inputs = features(
        entity, surface, surface, wind, effective_mass, immersion, air_normalized=True, medium_relative=True,
    )
    return inputs, targets, mask, condition


def make_bench(training, development):
    if min(training, development) < 32:
        raise ValueError("训练和开发的受力试验各需至少 32 条样本")
    data = {}
    provenance = []
    for name, pool, count in (("training", SeedPool.TRAINING, training),
                              ("development", SeedPool.DEVELOPMENT, development)):
        seeds = [seed_for(pool, 1_210_000 + index) for index in range(16)]
        builders = [np.random.default_rng(seed) for seed in seeds]
        observations = []
        for index in range(count):
            spot = index % len(seeds)
            row = _sample(builders[spot], index, name == "development")
            observations.append(row)
            provenance.append({
                "seed": seeds[spot], "split": name, "layout_family": f"stage-b-{name}-{row[3]}",
            })
        inputs, outputs, mask, conditions = zip(*observations, strict=True)
        data[name] = Bench(np.asarray(inputs, dtype=np.float32), np.asarray(outputs, dtype=np.float32),
                           np.asarray(mask, dtype=bool), conditions)
    provenance.extend((_route_provenance(), _air_provenance()))
    return data, audit_against_frozen(provenance)


def _route_provenance():
    return {"seed": seed_for(SeedPool.DEVELOPMENT, 1_210_099), "split": "development",
            "layout_family": "stage-b-development-flat-slides-and-river"}


def _air_provenance():
    return {"seed": seed_for(SeedPool.DEVELOPMENT, 1_210_117), "split": "development",
            "layout_family": "stage-b-development-freefall-projectile-lane"}


def stats(inputs, output, indices):
    sample = np.arange(len(inputs.targets))
    metrics = {}
    for i, name in enumerate(CHANNELS):
        positions = sample[inputs.mask[:, i]]
        target = inputs.targets[positions, i]
        error = np.abs(output[positions, i] - target)
        metrics[name] = {
            "mae": float(error.mean()), "zero_mae": float(target.mean()),
            "p99_error": float(np.quantile(error, .99)), "samples": len(positions),
        }
    channel_routes = {}
    labels = np.asarray(inputs.conditions)
    for condition in CONDITIONS:
        selected = indices[labels == condition]
        channel_routes[condition] = np.bincount(selected.ravel(), minlength=EXPERTS).tolist()
    return {"channels": metrics, "routes": channel_routes}


def _run_route(material, *, bed="soil", ice=0., wetness=0., water=0., flow=0., wind=0., elapsed=24, step=None):
    world = WorldState(WorldKey(_route_provenance()["seed"]), flat_ground=0.)
    chunk = world.chunk((0, 0))
    chunk.surface_material = bed
    chunk.water_depth[:] = water
    chunk.water_flow[:] = (flow, 0.)
    chunk.ice[:] = ice
    chunk.soil_wetness[:] = wetness
    chunk.wind[:] = (wind, 0., 0.)
    y = water + (.75 if water and not ice else .5)
    body = Entity("body", material, (64., y, 64.), mass=60. if material == "dry_wood" else 850.,
                  vel=(0., -1.5, 0.) if water and not ice else (3., 0., 0.))
    world.add(body)
    motion = physics.step if step is None else step
    for _ in range(elapsed):
        world.tick += 1
        motion(world, StepContext())
    return body.pos[0] - 64., body.pos[1], body.vel


def check_routes(candidate):
    zero = StageB(lambda data: np.zeros((len(data), len(CHANNELS)), dtype=np.float32))
    cases = {
        "dry_slide": ("dry_wood", {"bed": "rock"}),
        "wet_slide": ("dry_wood", {"wetness": .75}),
        "ice_slide": ("dry_wood", {"ice": .05, "water": 1.}),
        "gust_wood": ("dry_wood", {"wind": 38.}),
        "gust_rock": ("rock", {"wind": 38.}),
        "pool_wood": ("dry_wood", {"water": 2.6, "elapsed": 288}),
        "pool_metal": ("metal", {"water": 2.6, "elapsed": 288}),
        "current_wood": ("dry_wood", {"water": 2.6, "flow": 4.5, "elapsed": 96}),
        "current_metal": ("metal", {"water": 2.6, "flow": 4.5, "elapsed": 96}),
    }
    modes = (("reference", None), ("learned", candidate), ("zero", zero))
    report = {
        name: {label: _run_route(material, **config, step=step) for label, step in modes}
        for name, (material, config) in cases.items()
    }
    report["air_and_collisions"] = {label: _air_and_collisions(step) for label, step in modes}
    return report


def _air_and_collisions(step):
    advance = physics.step if step is None else step
    key = WorldKey(_air_provenance()["seed"])
    world = WorldState(key, flat_ground=0.)
    cloth = Entity("cloth", "cloth", (30., 22., 33.), half=(.72, .019, .61), mass=.45)
    rock = Entity("rock", "rock", (50., 22., 41.), mass=580.)
    for entity in (cloth, rock):
        world.add(entity)
    for _ in range(46):
        advance(world, StepContext())
    heights = {"cloth_height": cloth.pos[1], "rock_height": rock.pos[1]}

    impacts = {}
    for material in ("dry_wood", "rock"):
        world = WorldState(key, flat_ground=0.)
        point = Entity("point", "metal", (25., 3.4, 75.), mass=22., half=(.22, .052, .055), vel=(79., 0., 0.))
        wall = Entity("barrier", material, (29., 3.4, 75.), static=True, half=(.065, 1.2, .95))
        world.add(point)
        world.add(wall)
        accumulated = 0.
        for _ in range(6):
            ctx = StepContext()
            advance(world, ctx)
            accumulated += ctx.impacts.get(wall.id, 0.)
        impacts[material] = {"endpoint": point.pos[0], "speed": point.vel[0], "impact": accumulated}

    world = WorldState(key, flat_ground=0.)
    fast = Entity("fast", "rock", (46., 4.5, 98.), mass=310., vel=(48., 0., 0.))
    slow = Entity("slow", "dry_wood", (48.6, 4.5, 98.), mass=30.)
    world.add(fast)
    world.add(slow)
    advance(world, StepContext())
    return {**heights, "projectiles": impacts, "collision_momentum_change":
            fast.mass * (fast.vel[0] - 48.) + slow.mass * slow.vel[0]}


def route_checks(routes):
    learned = {name: details["learned"] for name, details in routes.items()}
    reference = {name: details["reference"] for name, details in routes.items()}
    air = learned["air_and_collisions"]
    control = reference["air_and_collisions"]
    return {
        "slide_order": learned["dry_slide"][0] < learned["wet_slide"][0] < learned["ice_slide"][0],
        "wind_moves_light_body": learned["gust_wood"][0] > learned["gust_rock"][0] + 1.,
        "floating_and_sinking": (learned["pool_wood"][1] > 2. and learned["pool_metal"][1] < .75),
        "current_drifts_light_body": learned["current_wood"][0] > learned["current_metal"][0] + 5.,
        "falling_thin_body": all(abs(air[key] - control[key]) < .5 for key in ("cloth_height", "rock_height")),
        "projectile_obstacles": all(
            abs(air["projectiles"][kind]["endpoint"] - control["projectiles"][kind]["endpoint"]) < .5
            for kind in ("dry_wood", "rock")
        ),
        "collision_momentum": abs(air["collision_momentum_change"] - control["collision_momentum_change"]) < 10.,
    }


def fit(bench, width, epochs, output, seed):
    import mlx.core as mx
    import mlx.nn as nn
    import mlx.optimizers as optim
    from mlx.utils import tree_flatten
    from safetensors.numpy import save_file

    from worldmodel.ml.moe_layers import SparseMoE

    training, development = bench["training"], bench["development"]
    mean, scale = fit_normalizer(training.features)
    out_scale = np.asarray([np.median(target[(target > 0.) & mask]) for target, mask in
                            zip(training.targets.T, training.mask.T, strict=True)], dtype=np.float32)
    train = mx.array((training.features - mean) / scale)
    dev = mx.array((development.features - mean) / scale)
    targets = mx.array(np.log1p(training.targets / out_scale))
    mask = mx.array(training.mask)
    weights = mx.array([2., 1., 1.6, 1.1, 1.5])
    model = SparseMoE(len(mean), len(out_scale), width=width, experts=EXPERTS)
    optimizer = optim.AdamW(learning_rate=.002)
    rng = np.random.default_rng(seed)

    def loss(inputs, expected, active):
        result, _, balance = model(inputs)
        error = (result - expected) * active
        total = (mx.square(error) * weights).sum() / active.sum()
        return total + .008 * balance

    grad = nn.value_and_grad(model, loss)
    best = float("inf")
    for epoch in range(epochs):
        for sample in np.array_split(rng.permutation(len(train)), max(1, len(train) // 768)):
            rows = mx.array(sample)
            value, gradients = grad(train[rows], targets[rows], mask[rows])
            optimizer.update(model, gradients)
            mx.eval(value, model.parameters(), optimizer.state)
        raw, _, _ = model.route(dev)
        error = float(np.sum(np.abs(decode(np.array(raw), out_scale) - development.targets)
                             / out_scale * development.mask) / development.mask.sum())
        if error < best:
            best = error
            tensors = {name: np.asarray(value.astype(mx.float16))
                       for name, value in tree_flatten(model.parameters())}
            tensors.update(input_mean=mean, input_scale=scale, output_scale=out_scale)
            with NamedTemporaryFile(dir=output.parent, delete=False) as temp:
                staging = Path(temp.name)
            try:
                save_file(tensors, staging, metadata={"format": MODEL_FORMAT, "width": str(width)})
                staging.replace(output)
            finally:
                staging.unlink(missing_ok=True)
        if (epoch + 1) % 5 == 0 or epoch == 0:
            print(f"第 {epoch + 1} 轮开发平均误差 {error:.5f}", flush=True)
    saved = StageB.load(output)
    # 路由同样使用部署时读取的 FP16 权重展开后的数据。
    from safetensors.numpy import load_file

    tensors = load_file(output)
    model.load_weights([(name, mx.array(tensors[name], dtype=mx.float32))
                        for name, _ in tree_flatten(model.parameters())])
    _, probes, _ = model.route(dev)
    measured = stats(development, saved.predict(development.features), np.asarray(probes))
    times = []
    for sample in development.features[:600]:
        before = perf_counter_ns()
        saved.predict(sample[None, :])
        times.append((perf_counter_ns() - before) / 1e6)
    measured["predict_cpu_p99_ms"] = float(np.quantile(times, .99))
    measured["parameters"] = sum(value.size for _, value in tree_flatten(model.parameters()))
    return measured, saved


def main():
    import mlx.core as mx

    parser = argparse.ArgumentParser(description="训练阶段 B 的运动受力候选")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--training", type=int, default=22000)
    parser.add_argument("--development", type=int, default=4000)
    parser.add_argument("--epochs", type=int, default=40)
    parser.add_argument("--width", type=int, default=48)
    parser.add_argument("--seed", type=int, default=371)
    parser.add_argument("--device", choices=("cpu", "gpu"), default="cpu")
    args = parser.parse_args()
    if not 8 <= args.width <= 256 or args.epochs < 1:
        parser.error("宽度应在 8 至 256 内且训练轮数必须为正")
    args.output.mkdir(parents=True)
    dataset, audit = make_bench(args.training, args.development)
    print(json.dumps(audit, ensure_ascii=False), flush=True)
    with mx.stream(getattr(mx, args.device)):
        mx.random.seed(args.seed)
        measured, candidate = fit(dataset, args.width, args.epochs, args.output / "stage-b.safetensors", args.seed)
    routes = check_routes(candidate)
    checks = route_checks(routes)
    report = {"audit": audit, "measured": measured, "routes": routes, "route_checks": checks,
              "passed": all(checks.values())}
    (args.output / "development.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    return int(not report["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
