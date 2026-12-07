"""生成独立样本、训练并复查 Chunk-G。"""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from time import perf_counter, perf_counter_ns

import numpy as np
from safetensors.numpy import save_file

from worldmodel.chunks.generator_ref import generate_chunk
from worldmodel.chunks.manager import ChunkManager, measure_chunk_p99, preload_radius, prepare_chunk
from worldmodel.exams.leakage import audit_against_frozen
from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.ml.model_chunk_g import (
    MODEL_FORMAT, METAL_MODEL_FORMAT, HYDRO_CHANNELS, LAND_CHANNELS, LAND_STEP, MAX_WIDTH, ChunkGenerator,
    make_features, read_inputs, read_weights,
)
from worldmodel.ml.eval_suite import latency_ms
from worldmodel.schema.protocol import Action
from worldmodel.schema.units import CHUNK_SIZE_M, DT, chunk_at
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim.engine import Simulator

_SEED_START = 4_800_000


def scenarios(split, count):
    if split not in ("training", "development") or count < 1:
        raise ValueError("Chunk-G 样本用途或数量无效")
    pool = SeedPool.TRAINING if split == "training" else SeedPool.DEVELOPMENT
    rng = np.random.default_rng(5078 + int(pool))
    rows = []
    for index in range(count):
        version = 1 if index % 7 == 0 else 2
        dry = index % 2 == 0
        x, z = map(int, rng.integers(-1200, 1201, size=2))
        if split == "training":
            coord = abs(x) + 12, z * 2 + int(not dry)
        else:
            coord = -abs(x) - 12, z * 2 + int(not dry)
        row = {
            "seed": seed_for(pool, _SEED_START + index),
            "split": split,
            "layout_family": f"chunk-g/{split}/v{version}/{'road' if dry else 'river'}",
            "coord": coord,
            "generator_version": version,
        }
        rows.append(row)
    return rows


def _key(row):
    return WorldKey(row["seed"], row["generator_version"])


def prepare_samples(rows, *, seed=718):
    rng = np.random.default_rng(seed)
    land_features, land_labels, hydro_features, hydro_labels = [], [], [], []
    for row in rows:
        key, coord = _key(row), row["coord"]
        reference = generate_chunk(key, coord)
        land, hydro = make_features(read_inputs(key, coord))
        terrain = reference.height[::LAND_STEP, ::LAND_STEP]
        biomes = reference.biome_weights[::LAND_STEP, ::LAND_STEP]
        land_targets = np.column_stack(((terrain.ravel() - 40.) / 20., biomes.reshape(-1, 3)))
        depth = reference.water_depth.ravel()
        hydro_targets = np.column_stack((depth > 0., depth, reference.water_flow.reshape(-1, 2)))
        land_rows = rng.choice(len(land), size=96, replace=False)
        near = np.flatnonzero(np.abs(hydro[:, 2]) < 1.3)
        hydro_rows = np.concatenate((
            rng.choice(len(hydro), size=48, replace=False),
            rng.choice(near, size=min(80, len(near)), replace=False),
        ))
        land_features.append(land[land_rows])
        land_labels.append(land_targets[land_rows])
        hydro_features.append(hydro[hydro_rows])
        hydro_labels.append(hydro_targets[hydro_rows])
    return tuple(np.concatenate(values).astype(np.float32)
                 for values in (land_features, land_labels, hydro_features, hydro_labels))


def fit_network(features, labels, *, mode, width, epochs, seed, device):
    import mlx.core as mx
    import mlx.nn as nn
    import mlx.optimizers as optim
    from mlx.utils import tree_flatten

    class Network(nn.Module):
        def __init__(self):
            super().__init__()
            self.encode = nn.Linear(features.shape[1], width)
            self.hidden = nn.Linear(width, width)
            self.decode = nn.Linear(width, labels.shape[1])

        def __call__(self, values):
            return self.decode(nn.silu(self.hidden(nn.silu(self.encode(values)))))

    def loss(current, x, y):
        forecast = current(x)
        if mode == "land":
            return mx.mean((forecast - y) ** 2 * mx.array([2., 1., 1., 1.]))
        wet = y[:, 0]
        cross_entropy = nn.losses.binary_cross_entropy(forecast[:, 0], wet)
        value_error = mx.mean((forecast[:, 1:] - y[:, 1:]) ** 2, axis=1)
        return .18 * cross_entropy + mx.mean(value_error * (.25 + 2.75 * wet))

    rng = np.random.default_rng(seed)
    with mx.stream(device):
        mx.random.seed(seed)
        model = Network()
        step_loss = nn.value_and_grad(model, loss)
        optimizer = optim.AdamW(learning_rate=.002, weight_decay=1e-5)

        def step(x, y):
            value, grads = step_loss(model, x, y)
            optimizer.update(model, grads)
            return value

        state = [model.state, optimizer.state]
        update = mx.compile(step, inputs=state, outputs=state)
        features = mx.array(features)
        labels = mx.array(labels)
        for epoch in range(epochs):
            order = rng.permutation(len(features))
            if epoch == epochs * 2 // 3:
                optimizer.learning_rate = .0007
            for start in range(0, len(order), 1024):
                selection = mx.array(order[start:start + 1024])
                value = update(features[selection], labels[selection])
                mx.eval(value, model.state, optimizer.state)
            print(f"{mode} {epoch + 1}/{epochs} loss={float(value):.6g}", flush=True)
        return {f"{mode}.{name}": np.asarray(tensor, dtype=np.float16)
                for name, tensor in tree_flatten(model.parameters())}


def _save_weights(path, arrays, *, model_format=MODEL_FORMAT):
    with NamedTemporaryFile(dir=path.parent, suffix=".safetensors", delete=False) as temporary:
        staging = Path(temporary.name)
    try:
        save_file(arrays, staging, metadata={"format": model_format})
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)


def _connected_water(depth):
    height, width = depth.shape
    wet = set(map(tuple, np.argwhere(depth > 0.)))
    frontier = [(row, 0) for row in range(height) if (row, 0) in wet]
    while frontier:
        row, col = frontier.pop()
        if (row, col) not in wet:
            continue
        if col == width - 1:
            return True
        wet.remove((row, col))
        frontier.extend(((row - 1, col), (row + 1, col), (row, col - 1), (row, col + 1)))
    return False


def _measures(candidate, rows):
    stats = {name: [] for name in ("height_rmse_m", "biome_mae", "depth_mae_m", "flow_mae_m_s")}
    wet_true = wet_false_positive = wet_false_negative = wet_n = 0
    rivers = connected = false_connected = 0
    for row in rows:
        key, coord = _key(row), row["coord"]
        reference, predicted = generate_chunk(key, coord), candidate(key, coord)
        height = predicted.height[1:-1, 1:-1] - reference.height[1:-1, 1:-1]
        biome = predicted.biome_weights[1:-1, 1:-1] - reference.biome_weights[1:-1, 1:-1]
        stats["height_rmse_m"].append(float(np.sqrt(np.mean(height ** 2))))
        stats["biome_mae"].append(float(np.mean(abs(biome))))
        depth = reference.water_depth[2:-2, 2:-2]
        flow = reference.water_flow[2:-2, 2:-2]
        out_depth = predicted.water_depth[2:-2, 2:-2]
        out_flow = predicted.water_flow[2:-2, 2:-2]
        expected_wet = depth > 0.
        observed_wet = out_depth > 0.
        connected_path = _connected_water(predicted.water_depth)
        if reference.river_centerline:
            rivers += 1
            connected += connected_path
        else:
            false_connected += connected_path
        if expected_wet.any():
            stats["depth_mae_m"].append(float(np.mean(abs(out_depth[expected_wet] - depth[expected_wet]))))
            stats["flow_mae_m_s"].append(float(np.mean(abs(out_flow[expected_wet] - flow[expected_wet]))))
        wet_true += int(expected_wet.sum())
        wet_n += expected_wet.size
        wet_false_positive += int((~expected_wet & observed_wet).sum())
        wet_false_negative += int((expected_wet & ~observed_wet).sum())
    return {
        **{name: float(np.mean(samples)) if samples else None for name, samples in stats.items()},
        "wet_cells": wet_true, "cells": wet_n,
        "wet_false_positive": wet_false_positive, "wet_false_negative": wet_false_negative,
        "river_chunks": rivers, "rivers_connected_by_wet_cells": connected,
        "dry_chunks_with_false_river": false_connected,
    }


def _zero_features(size):
    return lambda data: np.zeros((len(data), size), dtype=np.float32)


def _dev_route(candidate, p99):
    key = WorldKey(seed_for(SeedPool.DEVELOPMENT, _SEED_START + 100_000))
    coord = (-17, 3)
    x, z = ((axis + .5) * CHUNK_SIZE_M for axis in coord)
    origin = (x, 81., z)
    world = WorldState(key, generator=candidate)
    actor = Entity("rider", "flesh", origin, half=(.4, .4, .4), mass=75, kind="player", stance="flying")
    simulator = Simulator(world)
    errors = {"edge_height_m": 0., "edge_depth_m": 0., "edge_flow_m_s": 0., "edge_biome": 0.}
    unready_steps = penetrations = 0
    success = False
    with ChunkManager(key, p99_seconds=p99, generator=candidate) as manager:
        start = manager.visit(origin)
        manager.wait_for_preload(timeout=10.)
        world.chunk(coord, terrain=start)
        world.add(actor)
        preflight = (start, candidate(key, (coord[0] + 1, coord[1])))
        for field, label in (("height", "edge_height_m"), ("water_depth", "edge_depth_m"),
                             ("water_flow", "edge_flow_m_s"), ("biome_weights", "edge_biome")):
            errors[label] = float(abs(getattr(preflight[0], field)[:, -1] - getattr(preflight[1], field)[:, 0]).max())
        visited = {coord}
        route_ticks = 0
        turn = coord
        for heading in (1., -1.):
            vector = (heading, 0., 0.) if heading > 0. else (-.92, -.392, 0.)
            action = Action("waypoint", actor.id, vector=vector, amount=55.)
            for _ in range(int(11 * CHUNK_SIZE_M / (55. * DT))):
                px, _, pz = actor.pos
                ahead = chunk_at(px + heading * 55. * DT, pz)
                if terrain := manager.get_loaded(ahead):
                    world.chunk(ahead, terrain=terrain)
                simulator.step((action,))
                route_ticks += 1
                px, py, pz = actor.pos
                ground = manager.ground_height(px, pz)
                unready_steps += ground is None
                penetrations += ground is not None and py - actor.half[1] < ground - .02
                here = chunk_at(px, pz)
                manager.visit(actor.pos)
                if heading > 0.:
                    visited.add(here)
                    if len(visited) == 11:
                        turn = here
                        break
                elif ground is not None and abs(py - actor.half[1] - ground) < .02:
                    success = here[0] < turn[0]
                    break
        last = manager.current_chunk
        with TemporaryDirectory() as directory:
            save_path = Path(directory) / "chunk-map.json"
            manager.save(save_path)
            with ChunkManager.load(save_path, generator=candidate) as loaded:
                recovered = loaded.current_chunk
                exact = all(np.array_equal(getattr(last, name), getattr(recovered, name))
                            for name in ("height", "water_depth", "water_flow", "biome_weights"))
                exact &= (last.objects == recovered.objects and last.road_centerline == recovered.road_centerline
                          and last.river_centerline == recovered.river_centerline)
    return {**errors, "districts_crossed": len(visited) - 1, "route_ticks": route_ticks,
            "unready_steps": unready_steps,
            "penetrations": penetrations, "reverse_landed": success, "reload_exact": exact}


def train(output, *, training_count, development_count, width, epochs, device):
    import mlx.core as mx

    if not 8 <= width <= MAX_WIDTH or epochs < 1:
        raise ValueError("Chunk-G 网络宽度或轮数无效")
    output.mkdir(parents=True, exist_ok=False)
    training, development = scenarios("training", training_count), scenarios("development", development_count)
    audit = audit_against_frozen((*training, *development))
    (output / "provenance.json").write_text(
        json.dumps({"training": training, "development": development}, ensure_ascii=False) + "\n", encoding="utf-8",
    )
    print(json.dumps({"audit": audit}, ensure_ascii=False), flush=True)
    began = perf_counter()
    land, land_labels, hydro, hydro_labels = prepare_samples(training)
    sampled_seconds = perf_counter() - began
    device = mx.cpu if device == "cpu" else mx.gpu
    arrays = fit_network(land, land_labels, mode="land", width=width, epochs=epochs, seed=7, device=device)
    arrays.update(fit_network(hydro, hydro_labels, mode="hydro", width=width, epochs=epochs, seed=19, device=device))
    checkpoint = output / "chunk-g.safetensors"
    _save_weights(checkpoint, arrays)
    candidate = ChunkGenerator.load(checkpoint)
    zero_control = ChunkGenerator(_zero_features(LAND_CHANNELS), _zero_features(HYDRO_CHANNELS))
    inference_key = WorldKey(seed_for(SeedPool.DEVELOPMENT, _SEED_START + 100_000))
    benchmark_coords = ((i - 500, 1 + (i // 128) * 2) for i in range(1000))
    p99 = measure_chunk_p99(inference_key, benchmark_coords, generator=candidate)
    result = {
        "audit": audit,
        "training_chunks": len(training), "development_chunks": len(development),
        "training_land_points": len(land), "training_hydro_points": len(hydro),
        "sampling_elapsed_s": sampled_seconds,
        "model": _measures(candidate, development), "zero_control": _measures(zero_control, development),
        "parameter_count": sum(value.size for value in arrays.values()), "fp16_bytes": checkpoint.stat().st_size,
        "collision_generation_p99_ms": p99 * 1000, "preload_radius": preload_radius(p99),
        "development_route": _dev_route(candidate, p99),
    }
    (output / "evaluation.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2, ensure_ascii=False), flush=True)


def accelerate(source, output, *, development_count, benchmark_count):
    if development_count < 2 or benchmark_count < 2:
        raise ValueError("开发集与耗时量测至少各需两个样本")
    model_format, arrays = read_weights(source)
    if model_format != MODEL_FORMAT:
        raise ValueError("Metal 导出需要原版 Chunk-G 权重")
    output.mkdir(parents=True, exist_ok=False)
    checkpoint = output / "chunk-g.safetensors"
    with NamedTemporaryFile(dir=output, prefix=".chunk-g-", suffix=".safetensors", delete=False) as temporary:
        staged = Path(temporary.name)
    try:
        save_file(arrays, staged, metadata={"format": METAL_MODEL_FORMAT})
        result = _measure_metal(source, staged, development_count=development_count,
                                benchmark_count=benchmark_count)
        result["passed"] = bool(result["acceptance"]) and all(result["acceptance"].values())
        if result["passed"]:
            # 暂存与正式文件在同一目录，原子发布时拒绝覆盖任何同名文件。
            checkpoint.hardlink_to(staged)
        result["published"] = result["passed"]
    except (ImportError, OSError, RuntimeError, ValueError) as error:
        result = {
            "source": str(source), "format": METAL_MODEL_FORMAT, "passed": False, "published": False,
            "error": str(error),
        }
    finally:
        staged.unlink(missing_ok=True)

    report = json.dumps(result, indent=2, ensure_ascii=False)
    (output / "evaluation.json").write_text(report + "\n", encoding="utf-8")
    print(report, flush=True)
    return int(not result["passed"])


def _measure_metal(source, staged, *, development_count, benchmark_count):
    baseline = ChunkGenerator.load(source)
    model = ChunkGenerator.load(staged)
    _, arrays = read_weights(source)
    _, converted = read_weights(staged)
    weights_equal = all(np.array_equal(value, converted[name]) for name, value in arrays.items())

    rows = scenarios("development", development_count)
    # 两种设备交替跑同一批坐标，并轮换先后顺序分摊边界缓存优势。
    key = WorldKey(seed_for(SeedPool.DEVELOPMENT, _SEED_START + 200_000))
    samples = {"baseline": [], "metal": []}
    first_order = ("baseline", "metal")
    expected = {"height": 0., "water_depth": 0., "water_flow": 0., "biome_weights": 0.}
    predictors = {"baseline": baseline, "metal": model}
    for name in first_order:
        prepare_chunk(key, (-999, 37), generator=predictors[name])
    wet_mismatch = 0
    for count in range(benchmark_count):
        coord = (count - 320, 17 + (count // 32) * 2)
        versions = {}
        order = first_order if count % 2 == 0 else first_order[::-1]
        for name in order:
            start = perf_counter_ns()
            versions[name] = prepare_chunk(key, coord, generator=predictors[name]).terrain
            samples[name].append(perf_counter_ns() - start)
        for field, previous in expected.items():
            delta = getattr(versions["metal"], field) - getattr(versions["baseline"], field)
            expected[field] = max(previous, float(np.max(np.abs(delta))))
        wet_mismatch += np.count_nonzero(
            (versions["metal"].water_depth > 0.) != (versions["baseline"].water_depth > 0.),
        )
    performance = {name: latency_ms(values) for name, values in samples.items()}
    p99_seconds = performance["metal"]["p99_ms"] / 1000.

    cases = [(_key(row), row["coord"]) for row in rows[:16]]
    single = [model(world, coord) for world, coord in cases]
    with ThreadPoolExecutor(max_workers=4) as pool:
        threaded = list(pool.map(lambda case: model(*case), cases))
    thread_equivalent = all(
        all(np.array_equal(getattr(old, field), getattr(new, field)) for field in expected)
        and old.river_centerline == new.river_centerline and old.objects == new.objects
        for old, new in zip(single, threaded, strict=True)
    )
    result = {
        "source": str(source),
        "format": METAL_MODEL_FORMAT,
        "parameter_count": sum(value.size for value in arrays.values()),
        "fp16_bytes": staged.stat().st_size,
        "weights_exact": weights_equal,
        "all_fields_bitwise_equal_across_threads": thread_equivalent,
        "max_absolute_change_vs_numpy": expected,
        "wet_cell_classification_changes": int(wet_mismatch),
        "collision_generation_latency": performance,
        "development_chunks": development_count,
        "model": _measures(model, rows),
        "preload_radius": preload_radius(p99_seconds),
        "development_route": _dev_route(model, p99_seconds),
    }
    result["acceptance"] = _metal_acceptance(result)
    return result


def _metal_acceptance(result):
    route = result["development_route"]
    model = result["model"]
    changes = result["max_absolute_change_vs_numpy"]
    return {
        "all_weights_preserved": result["weights_exact"],
        "thread_determinism": result["all_fields_bitwise_equal_across_threads"],
        "wet_grid_unchanged": result["wet_cell_classification_changes"] == 0,
        "output_agrees_with_numpy": all(changes[field] < tolerance for field, tolerance in (
            ("height", .01), ("water_depth", .01), ("water_flow", .01), ("biome_weights", .001),
        )),
        "shared_edges_exact": all(route[field] == 0. for field in (
            "edge_height_m", "edge_depth_m", "edge_flow_m_s", "edge_biome",
        )),
        "interior_rivers_connected": model["river_chunks"] > 0
            and model["rivers_connected_by_wet_cells"] == model["river_chunks"]
            and model["dry_chunks_with_false_river"] == 0,
        "preload_and_collision": result["preload_radius"] == 2 and route["districts_crossed"] == 10
            and route["unready_steps"] == 0 and route["penetrations"] == 0 and route["reverse_landed"],
        "reloaded_fields_identical": route["reload_exact"],
    }


def main():
    parser = argparse.ArgumentParser(description="从共享边界训练无限区块生成模型")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--training-count", type=int, default=3200)
    parser.add_argument("--development-count", type=int, default=480)
    parser.add_argument("--width", type=int, default=48)
    parser.add_argument("--epochs", type=int, default=18)
    parser.add_argument("--device", choices=("cpu", "gpu"), default="cpu")
    parser.add_argument("--metal-source", type=Path, help="保留训练权重并验证 Metal 执行格式")
    parser.add_argument("--benchmark-count", type=int, default=120)
    args = parser.parse_args()
    if args.metal_source:
        return accelerate(args.metal_source, args.output, development_count=args.development_count,
                          benchmark_count=args.benchmark_count)
    train(args.output, training_count=args.training_count, development_count=args.development_count,
          width=args.width, epochs=args.epochs, device=args.device)


if __name__ == "__main__":
    raise SystemExit(main())
