"""S4 B 级群演的可复现本地配方。"""

from dataclasses import dataclass
from itertools import product


@dataclass(frozen=True)
class BodyProfile:
    label: str
    body_type: str
    height: float
    shoulder: float
    waist: float
    hip: float
    head: float


@dataclass(frozen=True)
class Faction:
    label: str
    fabric: tuple[float, float, float]
    dark_fabric: tuple[float, float, float]
    trim: tuple[float, float, float]
    cuff: float
    hem: float


@dataclass(frozen=True)
class Recipe:
    key: str
    profile: str
    faction: str
    face: str
    hair: str
    accessory: str
    trim: int


PROFILES = {
    "man-lean": BodyProfile("清瘦男", "男", 1.75, 0.175, 0.120, 0.148, 1.0),
    "man-broad": BodyProfile("宽肩男", "男", 1.86, 0.211, 0.157, 0.172, 1.05),
    "woman-petite": BodyProfile("娇小女", "女", 1.58, 0.140, 0.102, 0.141, 0.90),
    "woman-tall": BodyProfile("高挑女", "女", 1.74, 0.163, 0.116, 0.157, 0.96),
}

FACTIONS = {
    "huangfeng": Faction("黄枫谷", (0.55, 0.33, 0.095), (0.175, 0.105, 0.033), (0.85, 0.67, 0.27), .080, .215),
    "modao": Faction("魔道", (0.10, 0.072, 0.095), (0.035, 0.027, 0.043), (0.54, 0.145, 0.13), .090, .180),
    "xinggong": Faction("星宫", (0.25, 0.53, 0.62), (0.105, 0.205, 0.39), (0.74, 0.77, 0.69), .100, .235),
    "luoyun": Faction("落云宗", (0.32, 0.46, 0.29), (0.13, 0.22, 0.16), (0.73, 0.62, 0.30), .067, .190),
    "mulan": Faction("慕兰法士", (0.55, 0.25, 0.15), (0.22, 0.074, 0.04), (0.61, 0.45, 0.21), .063, .155),
}

FACES = {
    "oval": {"label": "椭圆脸", "tone": (0.59, 0.378, 0.276), "brow": .92, "jaw": .86, "nose": 1.06},
    "square": {"label": "阔颌脸", "tone": (0.48, 0.27, 0.169), "brow": 1.10, "jaw": 1.08, "nose": 1.16},
    "long": {"label": "长脸", "tone": (0.65, 0.442, 0.361), "brow": 1.02, "jaw": .92, "nose": .88},
}

HAIR = ("topknot", "crown", "pony")
ACCESSORIES = ("satchel", "talisman", "beads")


def recipes():
    for profile, faction, face, trim in product(PROFILES, FACTIONS, FACES, range(2)):
        profile_idx = list(PROFILES).index(profile)
        faction_idx = list(FACTIONS).index(faction)
        face_idx = list(FACES).index(face)
        hair = HAIR[(faction_idx + face_idx + trim) % len(HAIR)]
        accessory = ACCESSORIES[(profile_idx + face_idx * 2 + trim) % len(ACCESSORIES)]
        key = f"{profile}-{faction}-{face}-{trim + 1}"
        yield Recipe(key, profile, faction, face, hair, accessory, trim)


RECIPES = tuple(recipes())
