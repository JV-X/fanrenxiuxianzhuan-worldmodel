"""群演配方到已验收男女母型的映射和输入指纹校验。"""

from dataclasses import asdict
import hashlib
import json
from pathlib import Path

from .s4_crowd_catalog import FACTIONS, FACES, PROFILES, RECIPES


LEVELS = ("LOD0", "LOD1", "LOD2")

MOTHERS = {
    "male": {
        "directory": Path("visual-pilot/male-base/local-material-v4/rig"),
        "receipt": Path("visual-pilot/male-base/local-material-v4/unity-validation/inputs.json"),
        "hash_field": "sourceSha256",
    },
    "female": {
        "directory": Path("visual-pilot/realistic-crowd-pilot/hem-fall-repair/short-tunic"),
        "receipt": Path("visual-pilot/realistic-crowd-pilot/hem-fall-repair/short-tunic/female-handoff.json"),
        "hash_field": "sha256",
    },
}


def mother_for_recipe(recipe):
    """根据既有配方的性别档返回男女母型标识。"""
    try:
        body_type = PROFILES[recipe.profile].body_type
    except (AttributeError, KeyError) as error:
        raise ValueError(f"未知群演身形配方：{getattr(recipe, 'profile', None)}") from error

    if body_type == "男":
        return "male"
    if body_type == "女":
        return "female"
    raise ValueError(f"群演身形性别无效：{body_type}")


def sample_recipes():
    """选择覆盖五个门派、男女母型和四类身形的十套样本。"""
    profiles = tuple(PROFILES)
    selected = []
    for index, faction in enumerate(FACTIONS):
        for gender in ("man", "woman"):
            profile = next(name for name in profiles[index % 2::2] if name.startswith(gender + "-"))
            selected.append(next(recipe for recipe in RECIPES
                                 if recipe.profile == profile and recipe.faction == faction))
    return tuple(selected)


def source_levels(crowd_root, mother):
    """按 LOD0、LOD1、LOD2 顺序返回母型 GLB 的绝对路径。"""
    if mother not in MOTHERS:
        raise ValueError(f"未知群演母型：{mother}")

    root = Path(crowd_root).resolve(strict=True)
    paths = []
    for level in LEVELS:
        source = root / MOTHERS[mother]["directory"] / f"{level}.glb"
        try:
            path = source.resolve(strict=True)
        except FileNotFoundError as error:
            raise ValueError(f"{mother} 母型缺少模型档位：{level}") from error
        if not path.is_relative_to(root) or path.suffix.lower() != ".glb":
            raise ValueError(f"群演母型路径越界或格式错误：{path}")
        paths.append(path)
    return tuple(paths)


def appearance_for_recipe(recipe):
    """返回与原配方独立的可序列化外观参数。"""
    try:
        profile = PROFILES[recipe.profile]
        faction = FACTIONS[recipe.faction]
        face = FACES[recipe.face]
    except (AttributeError, KeyError) as error:
        raise ValueError(f"群演外观配方无效：{getattr(recipe, 'key', None)}") from error

    return {
        "profile": recipe.profile,
        "body": asdict(profile),
        "faction": recipe.faction,
        "fabric": list(faction.fabric),
        "dark_fabric": list(faction.dark_fabric),
        "trim_color": list(faction.trim),
        "cuff": faction.cuff,
        "hem": faction.hem,
        "face": recipe.face,
        "face_parameters": dict(face),
        "hair": recipe.hair,
        "accessory": recipe.accessory,
        "trim": recipe.trim,
    }


def _read_receipt(root, mother):
    receipt_path = (root / MOTHERS[mother]["receipt"]).resolve(strict=True)
    if not receipt_path.is_relative_to(root):
        raise ValueError(f"群演母型回执路径越界：{receipt_path}")
    try:
        data = json.loads(receipt_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"群演母型回执无法读取：{receipt_path}") from error

    rows = data.get("levels") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        raise ValueError(f"群演母型回执缺少档位清单：{receipt_path}")
    return receipt_path, rows


def verify_source_levels(crowd_root):
    """核对男女母型三档 GLB 与已保存的源文件交接指纹。"""
    root = Path(crowd_root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError(f"群演资产目录无效：{root}")

    result = {"count": 0, "mothers": {}}
    for mother in MOTHERS:
        paths = source_levels(root, mother)
        receipt_path, rows = _read_receipt(root, mother)
        if len(rows) != len(LEVELS):
            raise ValueError(f"{mother} 母型回执档位数量错误：{len(rows)}")

        records = {}
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError(f"{mother} 母型回执包含无效档位记录")
            level = row.get("asset")
            if level in records:
                raise ValueError(f"{mother} 母型回执存在重复档位：{level}")
            records[level] = row
        if records.keys() != set(LEVELS):
            raise ValueError(f"{mother} 母型回执档位不完整：{sorted(records)}")

        level_rows = []
        hash_field = MOTHERS[mother]["hash_field"]
        for level, path in zip(LEVELS, paths):
            receipt = records[level]
            expected_hash = receipt.get(hash_field)
            if not isinstance(expected_hash, str) or len(expected_hash) != 64:
                raise ValueError(f"{mother} {level} 回执哈希无效")
            try:
                int(expected_hash, 16)
            except ValueError as error:
                raise ValueError(f"{mother} {level} 回执哈希无效") from error

            actual_hash = hashlib.sha256(path.read_bytes()).hexdigest()
            if actual_hash != expected_hash:
                raise ValueError(f"{mother} {level} 模型与交接回执指纹不符")
            triangles = receipt.get("triangles")
            if type(triangles) is not int or triangles <= 0:
                raise ValueError(f"{mother} {level} 回执面数无效")

            level_rows.append({
                "asset": level,
                "file": path.relative_to(root).as_posix(),
                "sha256": actual_hash,
                "triangles": triangles,
            })

        result["mothers"][mother] = {
            "receipt": receipt_path.relative_to(root).as_posix(),
            "levels": level_rows,
        }
        result["count"] += len(level_rows)
    return result
