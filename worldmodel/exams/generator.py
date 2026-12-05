"""自参考世界导出可复现的 S1 监督样本。"""

import argparse
import gzip
import json
from collections.abc import Iterator
from dataclasses import fields, is_dataclass
from hashlib import sha256
from itertools import islice
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from worldmodel.chunks.boundary import coordinate_value, shared_boundary
from worldmodel.chunks.generator_ref import generate_chunk
from worldmodel.chunks.macro_map import macro_climate
from worldmodel.exams.leakage import audit_against_frozen, audit_manifest, check_provenance
from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.protocol import world_from_dict, world_to_dict
from worldmodel.schema.units import CHUNK_SIZE_M, SURFACE_CELLS, chunk_at
from worldmodel.schema.world_state import GENERATOR_VERSION, Entity, WorldKey, WorldState

DATASET_VERSION = 1
REFERENCE_VERSION = 1
SAMPLE_FAMILIES = ("Chunk-G", "Causal-MoE-F", "TimeSkip-T")
_SPLITS = {SeedPool.TRAINING: "training", SeedPool.DEVELOPMENT: "development"}
_LAYOUTS = {
    SeedPool.TRAINING: {
        "Chunk-G": "chunk-positive-east-bank",
        "Causal-MoE-F": "thermal-stepped-arc",
        "TimeSkip-T": "return-west-embankment",
    },
    SeedPool.DEVELOPMENT: {
        "Chunk-G": "chunk-negative-north-bank",
        "Causal-MoE-F": "thermal-crosswind-corridor",
        "TimeSkip-T": "return-south-canal",
    },
}


def _header(family, pool, key, variant):
    layout = _LAYOUTS[pool][family]
    return {
        "id": f"{family}/{key.seed}/{layout}/{variant}",
        "family": family,
        "split": _SPLITS[pool],
        "seed": key.seed,
        "layout_family": layout,
        "variant": variant,
        "dataset_version": DATASET_VERSION,
        "generator_version": key.generator_version,
        "reference_version": REFERENCE_VERSION,
    }


def _boundary_sample(key, axis, coord):
    boundary = shared_boundary(key, axis, coord)
    return {
        "key": [axis, *coord],
        "height": boundary.height.tolist(),
        "biome_weights": boundary.biome_weights.tolist(),
        "river": _record(boundary.river) if boundary.river is not None else None,
        "road": _record(boundary.road) if boundary.road is not None else None,
    }


def _chunk_rows(pool, key, index):
    if pool is SeedPool.TRAINING:
        x, z = 32 + index, -16 - index * 2
    else:
        x, z = -64 - index * 2, 24 + index * 4
    for offset, variant in enumerate(("road", "river")):
        coord = x, z + offset
        chunk = generate_chunk(key, coord)
        center_x, center_z = ((axis + 0.5) * CHUNK_SIZE_M for axis in coord)
        yield {
            **_header("Chunk-G", pool, key, variant),
            "input": {
                "coord": list(coord),
                "macro": _record(macro_climate(key, center_x, center_z)),
                "boundaries": {
                    "south": _boundary_sample(key, "x", coord),
                    "north": _boundary_sample(key, "x", (x, z + offset + 1)),
                    "west": _boundary_sample(key, "z", coord),
                    "east": _boundary_sample(key, "z", (x + 1, z + offset)),
                },
            },
            "target": {
                "height": chunk.height.tolist(),
                "water_depth": chunk.water_depth.tolist(),
                "water_flow": chunk.water_flow.tolist(),
                "biome_weights": chunk.biome_weights.tolist(),
                "river_centerline": _json_value(chunk.river_centerline),
                "road_centerline": _json_value(chunk.road_centerline),
                "objects": [_record(value) for value in chunk.objects],
            },
        }


def _json_value(value):
    if isinstance(value, (np.ndarray, np.generic)):
        return value.tolist()
    if is_dataclass(value):
        return _record(value)
    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    return value


def _record(value):
    return {field.name: _json_value(getattr(value, field.name)) for field in fields(value)}


def _snapshot(world, *, region=None):
    data = world_to_dict(world)
    if region is not None:
        data["local_weather"] = [entry for entry in data["local_weather"] if entry[0] == region]
        data["chunks"] = [chunk for chunk in data["chunks"] if chunk["coord"] == region]
        data["entities"] = [
            item for item in data["entities"] if chunk_at(item["pos"][0], item["pos"][2]) == region
        ]
    return _json_value(data)


def _thermal_world(key, pool, index, threshold, side):
    world = WorldState(key, flat_ground=0.)
    origin = (3 + index, -2) if pool is SeedPool.TRAINING else (-7 - index, 3)
    x, z = (coord * CHUNK_SIZE_M for coord in origin)
    offset = coordinate_value(key, "thermal-geometry", *origin) % 9
    x, z = x + 45 + offset, z + 42
    chunk = world.chunk(origin)
    if pool is SeedPool.TRAINING:
        material = "dry_wood"
        world.add(Entity("ballast", "rock", (x - 8, 0.5, z + 5), mass=650, static=True))
        world.add(Entity("carrier", "dry_wood", (x + 5, 1., z + 3), mass=18))
        wind = (6., 0., 2.)
    else:
        material = "live_wood"
        world.add(Entity("wall_a", "rock", (x - 7, 2., z), half=(1., 2., 4.), static=True))
        world.add(Entity("wall_b", "rock", (x + 7, 2., z), half=(1., 2., 4.), static=True))
        world.add(Entity("carrier", "metal", (x, 1., z + 7), mass=35))
        chunk.base_humidity = .65
        wind = (0., 0., -9.)
    extinction = threshold == "extinction"
    # 干燥材料的回落线比起燃线低 24℃。正负样本对称取到两侧。
    limit = MATERIALS[material].ignition - (24 if extinction else 0)
    world.add(Entity("ignition_target", material, (x, .5, z), mass=15, static=True,
                     temp=limit + (2 if side == "above" else -2), burning=extinction))
    return world, wind


def _trace_stages(world, wind, horizon):
    from worldmodel.schema.protocol import Action
    from worldmodel.sim.engine import DEFAULT_STAGES, Simulator

    stages = []

    def trace(phase, step):
        def traced(state, context):
            step(state, context)
            stages.append({
                "phase": phase,
                "state": _snapshot(state),
                "signals": _json_value({
                    "heat": context.heat,
                    "heat_sources": context.heat_sources,
                    "impacts": context.impacts,
                    "immersed": context.immersed,
                    "lightning": context.lightning,
                    "drafts": context.drafts,
                    "incoming_water": context.incoming_water,
                    "terrain_changes": sorted(context.terrain_changes),
                }),
            })
        return traced

    simulator = Simulator(world, stages=tuple(
        trace(phase, step) for phase, step in zip("ABCD", DEFAULT_STAGES, strict=True)
    ))
    interventions = {
        0: (Action("wind", source="sample_gust", vector=wind, duration=4),),
        1: (Action("push", target="carrier", vector=(3., 0., 1.)),),
    }
    for step in range(horizon):
        actions = interventions.get(step, ())
        events = simulator.step(actions)
        records = simulator.records.to_dict()
        yield {
            "tick": world.tick,
            "actions": _json_value(actions),
            "stages": stages.copy(),
            "events": _json_value(events),
            "records": _json_value({
                "entity_deltas": records["entity_deltas"],
                "terrain_deltas": records["terrain_deltas"],
                "crossings": records["crossings"],
                "render": simulator.records.render,
            }),
        }
        stages.clear()


def _causal_rows(pool, key, index):
    horizons = 1, 4
    for threshold in ("ignition", "extinction"):
        for side in ("below", "above"):
            world, wind = _thermal_world(key, pool, index, threshold, side)
            before = _snapshot(world)
            frames = list(_trace_stages(world, wind, max(horizons)))
            for horizon in horizons:
                yield {
                    **_header("Causal-MoE-F", pool, key, f"{threshold}-{side}-{horizon}"),
                    "threshold": threshold,
                    "threshold_side": side,
                    "horizon_ticks": horizon,
                    "input": before,
                    "frames": frames[:horizon],
                }


def _return_world(key, pool, index):
    world = WorldState(key, flat_ground=0.)
    if pool is SeedPool.TRAINING:
        region = (9 + index, -5)
        x, z = (coord * CHUNK_SIZE_M for coord in region)
        source_pos, target_pos = (x - 2., .5, z + 23.), (x + 2., .5, z + 23.)
        world.add(Entity("bank_rock", "rock", (x + 8., .5, z + 29.), static=True))
    else:
        region = (-13 - index, 8)
        x, z = (coord * CHUNK_SIZE_M for coord in region)
        source_pos, target_pos = (x + 31., .5, z - 2.), (x + 31., .5, z + 2.)
        world.add(Entity("wet_canvas", "cloth", (x + 42., .5, z + 10.), static=True, wetness=.8))
        world.add(Entity("sluice", "metal", (x + 23., .5, z + 9.), static=True))
    world.add(Entity("receiver", "dry_wood", target_pos, mass=12, static=True, temp=85.))
    world.chunk(region)
    return world, region, source_pos


def _timeskip_rows(pool, key, index):
    from worldmodel.sim.engine import Simulator

    for elapsed, fire_after in ((12, None), (24, 9), (48, 40)):
        world, region, source_pos = _return_world(key, pool, index)
        simulator = Simulator(world)
        before = _snapshot(world, region=region)
        simulator.unload(region)
        for step in range(elapsed):
            if step == fire_after:
                # 邻区的真实燃烧经 C/D 自动登记越界热量，供离屏区回放。
                world.add(Entity("neighbor_fire", "dry_wood", source_pos, static=True, temp=380.,
                                 fire_intensity=1., burning=True))
            simulator.step()
        crossings = simulator.records.entering(region, before["tick"], world.tick)
        if fire_after is not None and not crossings:
            raise ValueError("离屏样本的邻区火线未产生真实越界记录")
        simulator.restore(region)
        yield {
            **_header("TimeSkip-T", pool, key, f"{elapsed}-ticks"),
            "elapsed_ticks": elapsed,
            "input": {
                "region": list(region),
                "snapshot": before,
                "crossings": _json_value(crossings),
            },
            "target": _snapshot(world, region=region),
        }


def iter_samples(
    pool: SeedPool, family: str, *, count: int, start: int = 0
) -> Iterator[dict]:
    """count 表示各用途的种子数量，每个种子派生多条固定配方样本。"""
    if not isinstance(pool, SeedPool) or pool not in _SPLITS:
        raise ValueError("只允许为训练或开发用途制样")
    if type(count) is not int or count < 1 or type(start) is not int or start < 0:
        raise ValueError("count 必须为正整数，start 必须为非负整数")
    seed_for(pool, start + count - 1)
    builders = {
        "Chunk-G": _chunk_rows,
        "Causal-MoE-F": _causal_rows,
        "TimeSkip-T": _timeskip_rows,
    }
    if family not in builders:
        raise ValueError(f"未知样本类型：{family!r}")
    for index in range(start, start + count):
        yield from builders[family](pool, WorldKey(seed_for(pool, index)), index)


def _json_line(value) -> bytes:
    return (json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False,
                       sort_keys=True) + "\n").encode("utf-8")


def _write_shard(directory, name, split, family, rows):
    path = directory / name
    with path.open("wb") as raw, gzip.GzipFile(
        filename="", mode="wb", compresslevel=4, fileobj=raw, mtime=0
    ) as shard:
        for row in rows:
            shard.write(_json_line(row))
    return {
        "file": name,
        "family": family,
        "split": split,
        "rows": len(rows),
        "sha256": sha256(path.read_bytes()).hexdigest(),
    }


def _check_versions(record: dict) -> None:
    for field, expected in (
        ("dataset_version", DATASET_VERSION),
        ("generator_version", GENERATOR_VERSION),
        ("reference_version", REFERENCE_VERSION),
    ):
        if type(record.get(field)) is not int or record[field] != expected:
            raise ValueError(f"不支持的样本版本：{field}={record.get(field)!r}")


def read_manifest(path: Path) -> dict:
    manifest = json.loads(Path(path).read_text(encoding="utf-8"))
    _check_versions(manifest)
    if not isinstance(manifest.get("shards"), list) or not manifest["shards"]:
        raise ValueError("清单没有样本分片")
    return manifest


def read_shard(directory: Path, shard: dict) -> tuple[dict, ...]:
    """逐片核对校验值、行数、来源与时序后，返回 S2 可消费的样本。"""
    name = shard.get("file")
    if not isinstance(name, str) or Path(name).name != name or not name.endswith(".jsonl.gz"):
        raise ValueError(f"无效分片文件名：{name!r}")
    try:
        encoded = (Path(directory) / name).read_bytes()
        if sha256(encoded).hexdigest() != shard.get("sha256"):
            raise ValueError(f"分片 SHA-256 不匹配：{name}")
        rows = tuple(json.loads(line) for line in gzip.decompress(encoded).splitlines())
        if not rows or len(rows) != shard.get("rows"):
            raise ValueError(f"分片样本数量不匹配：{name}")
        for row in rows:
            _check_versions(row)
            if row["family"] != shard["family"] or row["split"] != shard["split"]:
                raise ValueError(f"分片内样本用途或类型不一致：{name}")
            if row["split"] not in _SPLITS.values():
                raise ValueError(f"无效样本用途：{row['split']}")
            check_provenance(row, row["split"])
            _validate_payload(row)
        return rows
    except (OSError, EOFError, KeyError, TypeError) as error:
        raise ValueError(f"无法读回样本分片 {name}：{error}") from error


def _validate_payload(row):
    if not isinstance(row["id"], str) or not row["id"]:
        raise ValueError("样本缺少编号")
    match row["family"]:
        case "Chunk-G":
            boundaries = row["input"]["boundaries"]
            if set(boundaries) != {"south", "north", "west", "east"}:
                raise ValueError("区块样本缺少共享边界")
            cells, vertices = SURFACE_CELLS, SURFACE_CELLS + 1
            target = row["target"]
            grids = [
                (target["height"], (vertices, vertices)),
                (target["water_depth"], (cells, cells)),
                (target["water_flow"], (cells, cells, 2)),
                (target["biome_weights"], (vertices, vertices, 3)),
            ]
            for boundary in boundaries.values():
                grids.extend([
                    (boundary["height"], (vertices,)),
                    (boundary["biome_weights"], (vertices, 3)),
                ])
            for values, shape in grids:
                grid = np.asarray(values, dtype=float)
                if grid.shape != shape or not np.isfinite(grid).all():
                    raise ValueError(f"区块样本格网应为 {shape}，且数值必须有限")
        case "Causal-MoE-F":
            frames = row["frames"]
            if not frames or len(frames) != row["horizon_ticks"]:
                raise ValueError("因果样本长度不符")
            start = _validated_snapshot(row["input"], row)
            for tick, frame in enumerate(frames, start.tick + 1):
                stages = frame["stages"]
                if frame["tick"] != tick or [stage["phase"] for stage in stages] != list("ABCD"):
                    raise ValueError("因果样本未按连续世界步和 A→B→C→D 排序")
                for stage in stages:
                    if _validated_snapshot(stage["state"], row).tick != tick:
                        raise ValueError("因果阶段状态与当前世界步不符")
        case "TimeSkip-T":
            before = _validated_snapshot(row["input"]["snapshot"], row)
            after = _validated_snapshot(row["target"], row)
            start, end = before.tick, after.tick
            region = tuple(row["input"]["region"])
            crossings = row["input"]["crossings"]
            event_ticks = [event["tick"] for event in crossings]
            if (before.chunks.keys() != {region} or after.chunks.keys() != {region}
                    or not start < end or end - start != row["elapsed_ticks"]
                    or event_ticks != sorted(event_ticks)
                    or any(not start < tick <= end for tick in event_ticks)
                    or any(tuple(event["to_region"]) != region for event in crossings)):
                raise ValueError("离屏区块、时长或跨区事件不符")
        case _:
            raise ValueError(f"未知样本类型：{row['family']!r}")


def _validated_snapshot(state, row):
    world = world_from_dict(state)
    if world.key != WorldKey(row["seed"], row["generator_version"]):
        raise ValueError("状态快照与样本世界种子或版本不一致")
    return world


def export_dataset(directory: Path, *, count: int = 1, shard_size: int = 4) -> Path:
    """先写入临时目录，通过逐片读回和隔离核查后发布整个目录。"""
    directory = Path(directory)
    if type(shard_size) is not int or shard_size < 1:
        raise ValueError("shard_size 必须为正整数")
    if directory.exists() and (not directory.is_dir() or any(directory.iterdir())):
        raise FileExistsError(f"样本输出目录已有内容：{directory}")
    if type(count) is not int or count < 1:
        raise ValueError("count 必须为正整数")
    for pool in _SPLITS:
        seed_for(pool, count - 1)
    audit_against_frozen(
        {"split": split, "seed": seed_for(pool, 0), "layout_family": layout}
        for pool, split in _SPLITS.items() for layout in _LAYOUTS[pool].values()
    )
    directory.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".samples-", dir=directory.parent) as temporary:
        staging = Path(temporary) / "dataset"
        staging.mkdir()
        shards = []
        for pool, split in _SPLITS.items():
            for family in SAMPLE_FAMILIES:
                iterator = iter_samples(pool, family, count=count)
                for number, rows in enumerate(iter(lambda: list(islice(iterator, shard_size)), [])):
                    name = f"{split}-{family.lower()}-{number:06d}.jsonl.gz"
                    shards.append(_write_shard(staging, name, split, family, rows))
        manifest = {
            "dataset_version": DATASET_VERSION,
            "generator_version": GENERATOR_VERSION,
            "reference_version": REFERENCE_VERSION,
            "shards": shards,
        }
        path = staging / "manifest.json"
        path.write_bytes(_json_line(manifest))
        audit_manifest(path)
        staging.replace(directory)
    return directory / "manifest.json"


def main() -> None:
    parser = argparse.ArgumentParser(description="导出并核对 S1 三类监督样本")
    parser.add_argument("output", type=Path, help="样本输出目录")
    parser.add_argument("--count", type=int, default=1, help="训练和开发各自的种子数量")
    parser.add_argument("--shard-size", type=int, default=4, help="单个分片中的最大样本条数")
    args = parser.parse_args()
    print(export_dataset(args.output, count=args.count, shard_size=args.shard_size))


if __name__ == "__main__":
    main()
