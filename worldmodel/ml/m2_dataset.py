"""导出参考模拟器的 M2 监督轨迹，并在训练前逐片重放和审计。"""

from argparse import ArgumentParser
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
import gzip
from hashlib import sha256
import json
from math import cos, isfinite, pi, sin
from pathlib import Path
from random import Random
import re
from tempfile import TemporaryDirectory

import numpy as np

from worldmodel.chunks.m2_geography import (
    BIOME_SPACING_M, LANDMARKS, M2_BIOMES, SPIRIT_SOURCE_GROUPS, geography_at,
)
from worldmodel.chunks.macro_map import macro_climate
from worldmodel.exams import grader as m1_grader, m2_grader
from worldmodel.ml.m2_geography_features import GEOGRAPHY_FEATURES, GEOGRAPHY_TARGETS, geography_features
from worldmodel.schema.units import (
    AIR_CELL_M, AIR_CELLS, AIR_LEVEL_HEIGHTS, CHUNK_SIZE_M, SURFACE_CELL_M, chunk_at,
)
from worldmodel.schema.world_state import GENERATOR_VERSION, WorldKey, WorldState, air_layer
from worldmodel.sim.m2_atmosphere import Atmosphere


M2_EXAM_PATH = m2_grader.MANIFEST_PATH
SPLITS = ("training", "development")
CLUSTERS = ("G", "A", "B", "C", "D", "T")
PREVIEW = "development-preview"
PRODUCTION = "production"
_SCHEMA_VERSION = 1
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_SOURCE_ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True, slots=True)
class M2Split:
    features: np.ndarray
    targets: np.ndarray
    feature_names: tuple[str, ...]
    target_names: tuple[str, ...]
    route_groups: np.ndarray | None = None


@dataclass(frozen=True, slots=True)
class _Recipe:
    id: str
    features: tuple[str, ...]
    targets: tuple[str, ...]
    sources: tuple[str, ...]
    configure: Callable
    replay: Callable
    probe_key: Callable = tuple
    production_ready: bool = False


def _geography_configuration(split, seed):
    random = Random(seed)
    key = WorldKey(seed)
    if split == "training":
        layout = "m2-west-wild-grid-and-north-spirit-slopes"
        tile_x, tile_z = random.randrange(-32, -10), random.randrange(12, 29)
        angle_start = 0.
        vertical_fractions = ((.74, .78), (1.08, 1.11))
        landmark_ids = ("shenshou-valley", "yan-clan-fortress", "coastal-mountain-port", "ice-fire-trial")
    else:
        layout = "m2-east-wild-grid-and-south-spirit-slopes"
        tile_x, tile_z = random.randrange(13, 33), random.randrange(-33, -13)
        angle_start = pi
        vertical_fractions = ((.79, .83), (1.12, 1.15))
        landmark_ids = ("tainan-market", "bloody-forbidden-ring", "spirit-abyss", "outer-sea-transport-hall")
    edge_x, edge_z = tile_x * BIOME_SPACING_M, tile_z * BIOME_SPACING_M
    inner_x = edge_x + random.uniform(.2, .8) * BIOME_SPACING_M
    inner_z = edge_z + random.uniform(.2, .8) * BIOME_SPACING_M
    points = []

    def ground(x, z):
        points.append([x, macro_climate(key, x, z).elevation_m, z])

    for step in (-SURFACE_CELL_M, 0., SURFACE_CELL_M):
        ground(edge_x + step, inner_z)
        ground(inner_x, edge_z + step)
        ground(edge_x + 3 * CHUNK_SIZE_M + step, inner_z)
    ground(edge_x, edge_z)
    for name in random.sample(landmark_ids, 2):
        landmark = LANDMARKS[name]
        x, z = (center + half * random.uniform(-.85, .85)
                for center, half in zip(landmark.center_xz, landmark.half_size_xz, strict=True))
        ground(x, z)

    for vein, eye in zip(SPIRIT_SOURCE_GROUPS["vein"], SPIRIT_SOURCE_GROUPS["eye"], strict=True):
        angle = angle_start + random.uniform(.15, pi - .15)
        for ((x, y, z), radius, _), fractions in ((eye, (.2, .9, 1.1)), (vein, (.9, 1.1))):
            for fraction in fractions:
                distance = radius * (fraction + random.uniform(-.025, .025))
                points.append([x + cos(angle) * distance, y, z + sin(angle) * distance])
        (x, y, z), radius, _ = eye
        points.extend([x, y + radius * random.uniform(low, high), z]
                      for low, high in vertical_fractions)
    return layout, {"positions": points}


def _geography_frames(key, configuration):
    positions = configuration["positions"]
    x, y, z = np.asarray(positions, dtype=np.float64).T
    rows = geography_features(key, x, z, y=y).tolist()
    frames = []
    for position, features in zip(positions, rows, strict=True):
        truth = geography_at(key, position)
        targets = [*(truth["biome_weights"][biome] for biome in M2_BIOMES),
                   truth["spirit_background"], truth["spirit_vein"], truth["spirit_eye"]]
        frames.append({"features": features, "targets": targets})
    return frames


def _air_cell(position):
    x, y, z = position
    return int(x // AIR_CELL_M), air_layer(y), int(z // AIR_CELL_M)


def _atmosphere_configuration(split, seed):
    random = Random(seed)
    offset_x, offset_z = (random.randrange(3, 10) * AIR_CELL_M + AIR_CELL_M / 2 for _ in range(2))
    speed = random.uniform(8., 20.)
    light_rain, heavy_rain = random.uniform(0., .15), random.uniform(.65, .95)
    if split == "training":
        layout = "m2-eastern-fog-rain-bank"
        x, z = 896. + offset_x, -768. + offset_z
        wind, offset = [speed, 0., 0.], (AIR_CELL_M, 0.)
        rain = [light_rain, heavy_rain]
    else:
        layout = "m2-southern-fog-rain-gap"
        x, z = -1536. + offset_x, 768. + offset_z
        wind, offset = [0., 0., -speed], (0., -AIR_CELL_M)
        rain = [heavy_rain, light_rain]
    height = AIR_LEVEL_HEIGHTS[1]
    return layout, {
        "positions": [[x, height, z], [x + offset[0], height, z + offset[1]]],
        "wind_mps": wind, "rain": rain,
        "pulses": {"miasma": random.uniform(.4, .85), "ghost": random.uniform(.25, .75)},
        "ticks": 6,
    }


def _atmosphere_frames(key, configuration):
    world = WorldState(key, flat_ground=0.)
    source, downwind = configuration["positions"]
    chunk = world.chunk(chunk_at(source[0], source[2]))
    chunk.wind[:] = configuration["wind_mps"]
    source_rain, downwind_rain = configuration["rain"]
    chunk.rain.fill(source_rain)
    cell_x, layer, cell_z = _air_cell(downwind)
    chunk.rain[layer, cell_z % AIR_CELLS, cell_x % AIR_CELLS] = downwind_rain

    gases = ("miasma", "ghost")
    releases = [configuration["pulses"][gas] for gas in gases]
    atmosphere = Atmosphere.from_dict({"pulses": [
        {"kind": gas, "position": source, "amount": dose, "tick": 1}
        for gas, dose in zip(gases, releases, strict=True)
    ]})
    conditions = [configuration["wind_mps"][0], configuration["wind_mps"][2], source_rain, downwind_rain]
    previous = [0., 0., 0., 0.]
    frames = []
    for tick in range(1, configuration["ticks"] + 1):
        active_releases = releases if tick == 1 else [0., 0.]
        world.tick = tick
        atmosphere.step(world)
        samples = [atmosphere.sample(world, position) for position in (source, downwind)]
        truth = [sample[gas] for gas in gases for sample in samples]
        frames.append({"tick": tick, "features": [*conditions, *active_releases, *previous], "targets": truth})
        previous = truth
    return frames


_AIR_TARGETS = ("source_miasma", "downwind_miasma", "source_ghost", "downwind_ghost")


_ORIGINAL_RECIPES = {
    "G": _Recipe(
        "macro-geography-raw-blueprint-v2",
        GEOGRAPHY_FEATURES,
        GEOGRAPHY_TARGETS,
        ("chunks/m2_geography.py", "chunks/macro_map.py", "ml/m2_geography_features.py",
         "schema/cultivation_field.py", "schema/world_state.py", "schema/units.py"),
        _geography_configuration,
        _geography_frames,
    ),
    "A": _Recipe(
        "advected-miasma-ghost-under-rain-v1",
        ("wind_x_mps", "wind_z_mps", "source_rain", "downwind_rain", "miasma_pulse", "ghost_pulse",
         *(f"previous_{name}" for name in _AIR_TARGETS)),
        _AIR_TARGETS,
        ("sim/m2_atmosphere.py", "sim/geometry.py", "schema/world_state.py", "schema/units.py"),
        _atmosphere_configuration,
        _atmosphere_frames,
        probe_key=_air_cell,
    ),
}


def _recipes(clusters, *, expanded=False, declared=None):
    recipes = {}
    for cluster in clusters:
        previous = _ORIGINAL_RECIPES.get(cluster)
        if previous is not None and (declared is None and not expanded
                                     or declared is not None and declared[cluster].get('recipe') == previous.id):
            recipes[cluster] = previous
            continue
        if cluster == 'G':
            from worldmodel.ml import m2_geography_map_data as source

            recipe = _Recipe(source.G_MAP_RECIPE_ID, source.G_MAP_FEATURES, source.G_MAP_TARGETS,
                             source.G_MAP_SOURCES, source.geography_map_configuration,
                             source.geography_map_frames, production_ready=True)
        elif cluster == 'A':
            from worldmodel.ml import m2_environment_candidate as source

            recipe = _Recipe(source.A_RECIPE_ID, source.A_FEATURES, source.A_TARGETS, source.A_SOURCES,
                             source.environment_configuration, source.environment_frames, source.environment_probe_key,
                             production_ready=True)
        elif cluster == 'B':
            from worldmodel.ml import m2_physics_candidate as source

            recipe = _Recipe('media-and-controlled-motion-v2', source.PHYSICS_FEATURES, source.PHYSICS_TARGETS,
                             source.PHYSICS_SOURCES, source.physics_configuration, source.physics_frames,
                             production_ready=True)
        elif cluster == 'C':
            from worldmodel.ml import m2_matter_candidate as source

            if declared is not None and declared[cluster].get('recipe') == source.C_RECIPE_ID:
                recipe = _Recipe(source.C_RECIPE_ID, source.C_FEATURES, source.C_TARGETS, source.C_SOURCES,
                                 source.configure_matter, source.matter_frames, production_ready=True)
            else:
                from worldmodel.ml import m2_matter_live_data as live

                recipe = _Recipe(live.RECIPE_ID, source.C_FEATURES, source.C_TARGETS, live.SOURCES,
                                 live.configure, live.frames, production_ready=True)
        elif cluster == 'D':
            from worldmodel.ml import m2_ecology_candidate as source

            recipe = _Recipe(source.D_RECIPE_ID, source.D_FEATURES, source.D_TARGETS, source.D_SOURCES,
                             source.ecology_configuration, source.ecology_frames, source.ecology_probe_key,
                             production_ready=True)
        else:
            from worldmodel.ml import m2_timeskip_candidate as source

            recipe = _Recipe(source.T_RECIPE_ID, source.T_FEATURES, source.T_TARGETS, source.T_SOURCES,
                             source.timeskip_configuration, source.timeskip_frames, production_ready=True)
        recipes[cluster] = recipe
    return recipes


def _json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False,
                       sort_keys=True) + "\n").encode("utf-8")


def _object_without_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"M2 JSON 字段重复：{key}")
        result[key] = value
    return result


def _read_json(raw):
    return json.loads(raw, object_pairs_hook=_object_without_duplicates)


def _digest(raw):
    return sha256(raw).hexdigest()


def _select_clusters(names):
    names = tuple(names)
    if (not names or any(not isinstance(name, str) or name not in CLUSTERS for name in names)
            or len(set(names)) != len(names)):
        raise ValueError(f"M2 数据专家簇无效或缺少可用配方：{names!r}")
    return tuple(cluster for cluster in CLUSTERS if cluster in names)


def _sources(recipes):
    paths = {"ml/m2_dataset.py"}
    for recipe in recipes.values():
        paths.update(recipe.sources)
    return {path: _digest((_SOURCE_ROOT / path).read_bytes()) for path in sorted(paths)}


def _source_match(declared, sources):
    # 只承认已验证等价的实现，仍逐行重放全部分片。
    revisions = {
        "sim/m2_magic.py": ("9279bae1db1667fc7de7fc35ecd87f44eed84373f1a09823f187595fc083f49e",
                            "0094717db70f68cf5b2dfd460a7975b1c57b64753f3fb84912f18396e6861dbc"),
        "sim/m2_relics.py": ("bf7faa1195bc4551035908cb5cd60a4feb01067300cc2727317529f3d4943387",
                            "ad07d34b87a8ef7e86fb93fffd10f7fda1ef2e621bc659ba363b98d2e7deaf3b"),
        "sim/m2_ecology.py": ("609becda9604532d11bd439bddff27876a02220f749e42f18046f0f27a41259d",
                            "057108efcbe412e633c155b150dc25ee52982e46bdfeb37e6d0d1554ac371f4c"),
        "ml/m2_environment_candidate.py": ("c42da8aa5e0010d2aacfa4bb603f65cc3881a4302141bf214a5738ce2af1c574",
                                            "0ef57ce60c80df0a29ebd188761b04fedc633955e4f271bb30365e75588af875"),
        "schema/protocol.py": ("970898922cf846009c49a15eaca63437c0ea13336ee8ac5ff599f12b1d88c512",
                                "2ca88d5546e7fd3995fa08a6d2c2ab8e5cbe6f86e19ba2015ef635738a1ecda6"),
        "schema/world_state.py": ("a1fedd078384c1ccf672028d8179e549577cad41d5275f206e283514ecb83525",
                                  "fd2085b5671f748d07000b642410469aa356f2a3012992dd3e0a7c82d4c251aa",
                                  "a1e1be615d17276d8f738985583392819d8a5afe5b51d40831a13b0603ea0ed3",
                                  "711dd26ac891bb61193386792f138ec95a7069b01987ecfcf14f997f026b56b3"),
        "sim/geometry.py": ("bc1e0024f5d73301c63109ecf2244bad45971010fbe9fafaab426679bda60ea6",
                            "a7b4badea2fc7a496e6c88060b9bd6ec19c977e1521c018c8a29f2037a6212b4",
                            "dde233736614ea90917aff03fa603c0da1260a88b8c2abe1dce61747b2a1f84a",
                            "2618973cec1d44fd18a554885f69b0b7a86a9479bb3458ad8f21aa36d450cb51",
                            "f99fa203b0e6c2d5085f9ff168ba97222d4515f87c6a9ac621e2e7daf17fa732"),
        "sim/m2_motion.py": ("bef3d745e836143a55b29f1ff86f08f6875ed9e0f81432b0069bbb49770be823",
                             "e33bd5f4584df03db79bba2057c09106abbcd3f000bad941c5a29b17e7e2819f",
                             "4047896b9d0bfece8f172363955e2e981bc7db0795185b8453bfa84b72a47abc"),
        "sim/stage_b_physics.py": ("2fefcc26a1fbac243aecf914ff7496430bfa49d302dac595e4bcf19dc7138e39",
                                   "a359e0f8ab9c58bdc7a1a62a595373ddcbf7e927e840212361ed12c7483d0aca",
                                   "628c74ca887f5d13fff39503ea1eecf13483d5134837bda0774b7527074ba306",
                                   "ad5a7ce52026de708961c8ea1983cae99e853955dbed2981b220795ca4f375e1"),
        "sim/stage_c_water.py": ("654a2150952122ddb30fa259208b45a14c4998500b1981e5dcb62f8c2c040e99",
                                 "3fc6c778c9f179da36cc3867a29567f3a0d969ccf4fe57d4cfce1a50cf043879"),
    }
    dataset_history = (
        "d9cde9a34e86903152e6ed58b25206b82d15aab71c2f4ab00dbd0f2c3ef42ae3",
        "dec6f3952e220ee6450b9b0e7b23d3c396396f4bd6570cd4b003cbd0c9cd7395",
        "89ae0a566c586ebb0432e75820b9da99ca9c5a3ddeb595f012af51e85f623f0e",
        "8b6b41dddd8d851424966e710e179a97e17d6287e4aa3e83ab2eff312d877804",
        "013daa946a2ac726a87eb74a20f59441dc287fc67054881bdb77efcfeaa62cd6",
        "e7fb486cc9e423f6d46b1084a811fbe890cff6825b7ffe22f154dadfaebf53f3",
        "e7051194eaf4da5beb0909f2d51a34e354a815f42d443a169d2f17c266086ea3",
        "be5329499f43dd0573550d4534586e3d8dbba597a92e4f656e6a0543c87879a3",
        "f372e0222ba0577e26563bc7c3af51718e67de42c0f2722aedbd56cf3974e590",
    )
    if not isinstance(declared, dict) or declared.keys() != sources.keys():
        return False
    for path, digest in declared.items():
        current = sources[path]
        if digest == current or (path == "ml/m2_dataset.py" and digest in dataset_history):
            continue
        history = revisions.get(path)
        if history is None or current != history[0] or digest not in history[1:]:
            return False
    return True


def _schemas(recipes):
    schemas = {}
    for cluster, recipe in recipes.items():
        schemas[cluster] = {"recipe": recipe.id, "features": list(recipe.features), "targets": list(recipe.targets)}
    return schemas


def _frozen_fingerprints(scope):
    lock_digest = None
    if scope == PRODUCTION:
        lock_path = M2_EXAM_PATH.with_suffix(".lock.json")
        try:
            lock_digest = _digest(lock_path.read_bytes())
        except OSError as error:
            raise ValueError("M2 正式数据需要完整考卷的 SHA-256 冻结清单") from error
    return {
        "m1_manifest_sha256": _digest(m1_grader.MANIFEST_PATH.read_bytes()),
        "m2_manifest_sha256": _digest(M2_EXAM_PATH.read_bytes()),
        "m2_lock_sha256": lock_digest,
    }


def _qualify_reference(scope, recipes):
    fingerprints = _frozen_fingerprints(scope)
    if scope == PRODUCTION:
        result = m2_grader.grade_exam(manifest_path=M2_EXAM_PATH)
        if (result["status"] != "passed" or not result["coverage"]["complete"]
                or result.get("checks_passed") is not True or result.get("critical_errors") != 0):
            raise ValueError("M2 正式数据需要参考模拟器满分通过 M1 七组和 M2 两卷")
        preview = [cluster for cluster, recipe in recipes.items() if not recipe.production_ready]
        if preview:
            raise ValueError(f"M2 专家簇尚无正式制样配方：{', '.join(preview)}")
    return fingerprints


def _points(value):
    if isinstance(value, dict):
        for child in value.values():
            yield from _points(child)
    elif isinstance(value, list):
        if len(value) == 3 and all(type(coordinate) in (float, int) for coordinate in value):
            if all(abs(coordinate) < 2**53 and isfinite(coordinate) for coordinate in value):
                # 用进入训练特征后的精度比对位置，忽略数值表示的微小差别。
                yield tuple(map(float, np.asarray(value, dtype=np.float32)))
        else:
            for child in value:
                yield from _points(child)


def _frozen_probes(scope):
    m1_cases = (case for group in m1_grader.load_manifest()["groups"] for case in group["cases"])
    m2_manifest = m2_grader.load_manifest(M2_EXAM_PATH, draft=scope == PREVIEW)
    m2_cases = (case for paper in m2_manifest["papers"] for case in paper["cases"])
    return {
        point for cases in (m1_cases, m2_cases)
        for case in cases for point in _points(case.get("inputs", case.get("steps", [])))
    }


def _parameters(start, count, shard_size):
    if (type(start) is not int or start < 0 or type(count) is not int or count < 1
            or type(shard_size) is not int or shard_size < 1):
        raise ValueError("M2 样本的起始序号、种子数量或分片大小无效")
    for split in SPLITS:
        m2_grader.m2_seed_for(split, start + count - 1)


def _expected_shards(clusters, start, count, shard_size):
    for split in SPLITS:
        for cluster in clusters:
            for number, first in enumerate(range(start, start + count, shard_size)):
                stop = min(first + shard_size, start + count)
                yield {
                    "file": f"{split}-{cluster.lower()}-{number:06d}.jsonl.gz",
                    "split": split, "cluster": cluster, "seed_start": first, "rows": stop - first,
                }


def _row(split, cluster, index, recipe=None):
    seed = m2_grader.m2_seed_for(split, index)
    if recipe is None:
        recipe = _recipes((cluster,))[cluster]
    layout, config = recipe.configure(split, seed)
    return {
        "id": f"m2-{split}-{cluster.lower()}-{index}", "split": split, "cluster": cluster,
        "seed": seed, "layout_family": layout, "configuration": config,
        "frames": recipe.replay(WorldKey(seed), config),
    }


def _shard_rows(directory, declared, expected, recipe):
    name = expected["file"]
    if (not isinstance(declared, dict) or declared.keys() != expected.keys() | {"sha256"}
            or _json_bytes({key: declared[key] for key in expected}) != _json_bytes(expected)):
        raise ValueError(f"M2 分片记录与清单范围不一致：{name}")
    checksum = declared["sha256"]
    if not isinstance(checksum, str) or not _SHA256.fullmatch(checksum):
        raise ValueError(f"M2 分片缺少有效 SHA-256：{name}")
    path = directory / name
    if path.is_symlink():
        raise ValueError(f"M2 分片需要目录内的常规文件：{name}")
    try:
        raw = path.read_bytes()
        if _digest(raw) != checksum:
            raise ValueError(f"M2 分片 SHA-256 不匹配：{name}")
        lines = gzip.decompress(raw).splitlines()
        if len(lines) != expected["rows"]:
            raise ValueError(f"M2 分片样本数不匹配：{name}")
        for offset, line in enumerate(lines):
            row = _read_json(line)
            replayed = _row(expected["split"], expected["cluster"], expected["seed_start"] + offset, recipe)
            if _json_bytes(row) != _json_bytes(replayed):
                raise ValueError(f"M2 分片来源、配置或参考真值重放不一致：{replayed['id']}")
            yield row
    except (OSError, EOFError) as error:
        raise ValueError(f"无法读回 M2 分片：{name}") from error


def _scan(path, require_production, collect=None, *, qualified=None):
    path = Path(path)
    if path.is_dir():
        path = path / "manifest.json"
    raw = path.read_bytes()
    manifest = _read_json(raw)
    if (not isinstance(manifest, dict) or manifest.keys() != {
            "schema_version", "generator_version", "scope", "seed_start", "seeds_per_split", "shard_size",
            "sources", "reference", "schemas", "shards",
    } or type(manifest["schema_version"]) is not int or manifest["schema_version"] != _SCHEMA_VERSION
            or type(manifest["generator_version"]) is not int or manifest["generator_version"] != GENERATOR_VERSION):
        raise ValueError("M2 数据清单结构或版本无效")

    scope = manifest["scope"]
    if scope not in (PREVIEW, PRODUCTION):
        raise ValueError(f"M2 数据清单用途无效：{scope!r}")
    if require_production and scope != PRODUCTION:
        raise ValueError("M2 开发预览不能用于正式训练")
    if not isinstance(manifest["schemas"], dict) or not all(isinstance(row, dict) for row in manifest["schemas"].values()):
        raise ValueError("M2 数据特征定义无效")
    clusters = _select_clusters(manifest["schemas"])
    recipes = _recipes(clusters, declared=manifest['schemas'])
    reference = _qualify_reference(scope, recipes) if qualified is None else qualified
    if manifest["reference"] != reference:
        raise ValueError("M2 数据记录的冻结来源 SHA-256 已变化")
    sources = _sources(recipes)
    if not _source_match(manifest["sources"], sources) or manifest["schemas"] != _schemas(recipes):
        raise ValueError("M2 数据的参考来源或特征与目标定义已变化")
    start, count, shard_size = manifest["seed_start"], manifest["seeds_per_split"], manifest["shard_size"]
    _parameters(start, count, shard_size)
    shards = manifest["shards"]
    shards_per_group = (count + shard_size - 1) // shard_size
    if not isinstance(shards, list) or len(shards) != len(SPLITS) * len(clusters) * shards_per_group:
        raise ValueError("M2 数据清单的训练与开发分片不完整")

    frozen_points = _frozen_probes(scope)
    frozen_probes = {(cluster, recipe.probe_key(point)) for cluster, recipe in recipes.items()
                     for point in frozen_points}
    probes = {"frozen": frozen_probes, **{split: set() for split in SPLITS}}
    totals = {split: {cluster: 0 for cluster in clusters} for split in SPLITS}

    def provenance_rows():
        for declaration, expected in zip(shards, _expected_shards(clusters, start, count, shard_size), strict=True):
            split, cluster = expected["split"], expected["cluster"]
            recipe = recipes[cluster]
            probe_key = recipe.probe_key
            for row in _shard_rows(path.parent, declaration, expected, recipe):
                positions = {(cluster, probe_key(point)) for point in _points(row["configuration"]["positions"])}
                if any(positions & keys for owner, keys in probes.items() if owner != split):
                    raise ValueError(f"M2 样本配置探针复用了其他用途的位置：{row['id']}")
                probes[split].update(positions)
                totals[split][cluster] += len(row["frames"])
                if collect is not None:
                    collect(row)
                yield row

    isolation = m2_grader.audit_isolation(provenance_rows(), manifest_path=M2_EXAM_PATH)
    if _frozen_fingerprints(scope) != reference or _sources(recipes) != sources:
        raise ValueError("M2 数据读回期间考卷或参考来源发生变化")
    return {
        **isolation, "scope": scope, "production_ready": scope == PRODUCTION,
        "manifest_sha256": _digest(raw), "reference": reference,
        "reference_configuration_overlaps": 0,
        "shards": len(shards), "frames": sum(sum(sizes.values()) for sizes in totals.values()),
        "schemas": _schemas(recipes),
        "frames_by_split_and_cluster": totals,
    }


def audit_m2_dataset(path: Path, *, require_production: bool = False) -> dict:
    """核对完整清单、实际分片、真值重放及 M1/M2 考卷隔离。"""
    return _scan(path, require_production)


def read_m2_dataset(path: Path, *, require_production: bool = False) -> Iterator[dict]:
    """返回完成全量审计后可用的轨迹。大批训练用 load_m2_split。"""
    rows = []
    _scan(path, require_production, rows.append)
    return iter(rows)


def _load_cluster_splits(path, splits, cluster, require_production):
    if any(split not in SPLITS for split in splits) or cluster not in CLUSTERS:
        raise ValueError("M2 样本用途或专家簇无效")
    columns = {split: ([], [], []) for split in splits}

    def collect(row):
        if row["split"] in columns and row["cluster"] == cluster:
            features, targets, groups = columns[row["split"]]
            group = groups[-1] if groups else -1
            previous_tick = None
            for frame in row["frames"]:
                tick = frame.get("tick")
                if tick is None or tick != previous_tick:
                    group += 1
                previous_tick = tick
                features.append(frame["features"])
                targets.append(frame["targets"])
                groups.append(group)

    audit = _scan(path, require_production, collect)
    samples = {}
    for split, (features, targets, groups) in columns.items():
        if not features:
            raise ValueError(f"M2 数据清单没有 {cluster} 簇的 {split} 样本")
        schema = audit['schemas'][cluster]
        route_groups = np.asarray(groups, dtype=np.int64)
        route_groups.flags.writeable = False
        samples[split] = M2Split(np.asarray(features, dtype=np.float32), np.asarray(targets, dtype=np.float32),
                                 tuple(schema['features']), tuple(schema['targets']), route_groups)
    return samples, audit


def load_m2_split(path: Path, split: str, cluster: str, *, require_production: bool = False) -> M2Split:
    """将一簇指定用途的轨迹展开为浮点数组。"""
    samples, _ = _load_cluster_splits(path, (split,), cluster, require_production)
    return samples[split]


def load_m2_training_dataset(path: Path, cluster: str, *, require_production: bool = False) -> tuple[M2Split, M2Split, dict]:
    """同一次参考与分片审计返回指定簇的训练集、开发集和审计报告。"""
    samples, audit = _load_cluster_splits(path, SPLITS, cluster, require_production)
    return samples["training"], samples["development"], audit


def export_m2_dataset(directory: Path, *, count: int = 1, start: int = 0, shard_size: int = 4,
                      scope: str = PREVIEW, clusters: Iterable[str] = ("G",), expanded: bool = False) -> Path:
    """生成确定性分片，读回审计后一次发布整个目录。"""
    _parameters(start, count, shard_size)
    if scope not in (PREVIEW, PRODUCTION):
        raise ValueError(f"M2 数据制样用途无效：{scope!r}")
    directory = Path(directory)
    if directory.is_symlink() or (directory.exists() and (not directory.is_dir() or any(directory.iterdir()))):
        raise FileExistsError(f"M2 样本输出目录已有内容：{directory}")
    clusters = _select_clusters(clusters)
    recipes = _recipes(clusters, expanded=expanded or scope == PRODUCTION)
    reference = _qualify_reference(scope, recipes)
    sources = _sources(recipes)
    directory.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory.parent, prefix=".m2-data-") as temporary:
        staging = Path(temporary) / "dataset"
        staging.mkdir()
        shards = []
        for shard in _expected_shards(clusters, start, count, shard_size):
            file = staging / shard["file"]
            with file.open("wb") as raw, gzip.GzipFile(
                filename="", mode="wb", compresslevel=4, fileobj=raw, mtime=0,
            ) as destination:
                first = shard["seed_start"]
                for index in range(first, first + shard["rows"]):
                    destination.write(_json_bytes(_row(shard["split"], shard["cluster"], index, recipes[shard['cluster']])))
            shards.append({**shard, "sha256": _digest(file.read_bytes())})
        manifest = {
            "schema_version": _SCHEMA_VERSION, "generator_version": GENERATOR_VERSION, "scope": scope,
            "sources": sources, "reference": reference, "schemas": _schemas(recipes), "shards": shards,
            "seed_start": start, "seeds_per_split": count, "shard_size": shard_size,
        }
        path = staging / "manifest.json"
        path.write_bytes(_json_bytes(manifest))
        _scan(path, scope == PRODUCTION, qualified=reference)
        staging.replace(directory)
    return directory / "manifest.json"


def main() -> None:
    parser = ArgumentParser(description="生成或审核 M2 参考真值轨迹数据")
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser("export", help="导出并审计训练与开发分片")
    export.add_argument("directory", type=Path)
    export.add_argument("--count", type=int, default=1)
    export.add_argument("--start", type=int, default=0)
    export.add_argument("--shard-size", type=int, default=4)
    export.add_argument("--scope", choices=(PREVIEW, PRODUCTION), default=PREVIEW)
    export.add_argument("--clusters", choices=CLUSTERS, nargs="+", default=("G",))
    export.add_argument('--expanded', action='store_true', help='预览新版 G/A 与其他专家簇的合同')
    audit = commands.add_parser("audit", help="读回数据并核对冻结参考")
    audit.add_argument("path", type=Path)
    audit.add_argument("--require-production", action="store_true")
    args = parser.parse_args()
    if args.command == "export":
        print(export_m2_dataset(args.directory, count=args.count, start=args.start, shard_size=args.shard_size,
                                scope=args.scope, clusters=args.clusters, expanded=args.expanded))
    else:
        print(json.dumps(audit_m2_dataset(args.path, require_production=args.require_production), ensure_ascii=False))


if __name__ == "__main__":
    main()
