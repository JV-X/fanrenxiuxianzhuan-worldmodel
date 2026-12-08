"""生成 S4 八群系试制拼图及原片取证的局部地标。"""

import argparse
import json
import math
import random
import sys
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import file_sha256, glb_document, load_glb, object_mesh_report, pbr_check

ROOT = Path(__file__).resolve().parents[2]
KIT_PATH = ROOT / "assets/production/s4_common_kit/landmark-kit"
LANDMARK_PATH = ROOT / "assets/production/s4_batch1_tiannan/landmarks"
TIANNAN_CORE_PATH = LANDMARK_PATH / "core-region"
TIANNAN_CORE_EVIDENCE = TIANNAN_CORE_PATH / "evidence.json"
YAN_FORTRESS_PATH = LANDMARK_PATH / "yan-fortress-route"
STAR_SEA_PATH = ROOT / "assets/production/s4_batch2_xinghai/landmarks"
SACRED_MOUNTAIN_PATH = STAR_SEA_PATH / "ports/sacred-mountain"
SACRED_MOUNTAIN_EVIDENCE = SACRED_MOUNTAIN_PATH / "evidence.json"
XUTIAN_PALACE_PATH = STAR_SEA_PATH / "xutian-palace"
XUTIAN_PALACE_EVIDENCE = XUTIAN_PALACE_PATH / "evidence.json"
MULAN_PATH = ROOT / "assets/production/s4_batch3_mulan/landmarks"
LUOYUN_BREAKTHROUGH_PATH = MULAN_PATH / "luoyun-breakthrough"
LUOYUN_BREAKTHROUGH_EVIDENCE = LUOYUN_BREAKTHROUGH_PATH / "evidence.json"
HUANGLONG_DEFENSE_PATH = MULAN_PATH / "huanglong-defense"
HUANGLONG_DEFENSE_EVIDENCE = HUANGLONG_DEFENSE_PATH / "evidence.json"
BENCHMARKS = ROOT / "assets/production/s0_benchmarks/qc/scene"
CATALOG = ROOT / "assets/catalog/ep001_202/whitelist_reviewed.json"
PILOT_CATALOG = ROOT / "assets/catalog/s0_pilot/whitelist_ep001_017.json"
TILE_RADIUS = 32.0
GRID = 32
ROUTE_Y = (-28, -23, -16, -10)


@dataclass(frozen=True)
class Layout:
    id: str
    title: str
    ground: str
    evidence: tuple[str, ...] = ()
    reference_features: str = ""
    procedural_scope: str = ""
    route: tuple[tuple[float, float, float], ...] = ()
    required_route_support: tuple[str, ...] = ()
    flight: tuple[tuple[float, float, float], ...] = ()

    @property
    def scope(self):
        return "reference-blockout" if self.evidence else "procedural"


BIOMES = (
    Layout("pine-valley", "天南松桃山谷", "moss"),
    Layout("yue-town", "越国城镇古道", "earth", ("yan-clan-fortress-ep018", "yan-fortress-day-market-ep020"),
           "中央拱桥、小亭、分层檐楼、灯市和后方城门", "具体进深、尾街、尺度和背面采用自由补景"),
    Layout("forbidden-swamp", "禁地瘴沼溶洞", "swamp"),
    Layout("ancient-battlefield", "荒原古战场", "ash", ("gold-drum-battlefield-ruins-ep052",),
           "坡地、毁坏木架和局部余烬", "视线外地形、残件尺寸和取景路径自由补景"),
    Layout("star-sea", "乱星海群岛深海", "sand"),
    Layout("holy-mountain", "圣山修仙巨城地貌", "granite"),
    Layout("ice-fire-palace", "极寒熔岩古殿", "scoria"),
    Layout("nether-wastes", "阴冥鬼雾荒域", "waste"),
)
LANDMARKS = (
    Layout("yan-clan-fortress", "燕家堡灯市街段", "earth", ("yan-clan-fortress-ep018", "yan-fortress-day-market-ep020"),
           "中央拱桥、小亭、分层檐楼、灯市和后方城门", "镜头外街巷、尺度和建筑背面按可漫游布局补全"),
    Layout("hundred-herb-garden", "百药园题石步道", "moss", ("hundred-herb-garden-marker-valley-ep050",),
           "题石、错层坡道、瀑水岩壁和黄红枝叶", "题石刻字采用本地排印，瀑布宽度、坡度和相邻崖体以自由补景补全"),
    Layout("yellow-maple-terrace", "黄枫谷牵机堂殿台", "granite", ("yellow-maple-cliff-terrace-ep053",),
           "贴岩多重檐、临崖前台、中央八边形地纹", "建立半开敞殿台，室内和镜头外山峰为自由补景"),
)
TIANNAN_CORE_LANDMARKS = (
    Layout("tainan-market", "太南谷坊市", "earth", ("ep008-tainan-market",),
           "幽林边缘的灯市、布棚木摊、商贩器物、石道及多重檐高塔",
           "原片分别拍到街摊与高塔。试制以同一条街连接，市口、塔内首层和镜头外方位属自由补景",
           ((0, -28, 0), (0, -18, .12), (1.0, -8, .42), (1.0, 3, .42), (0, 12, .42), (0, 19, .77))),
    Layout("shenshou-valley", "神手谷药庐", "moss",
           ("ep001-shenshou-valley", "ep002-shenshou-apothecary", "ep002-waterfall-valley"),
           "峭壁夹谷、林间飞瀑、药圃、木庐前棚和台案",
           "以可见的场景次序串接峡谷、棚园和药庐。路径尺度、院门、棚园背面和室内动线属自由补景",
           ((0, -28, 0), (0, -18, 0), (-1.25, -7, 0), (-1.25, 5, 0), (0, 11, 0), (0, 19, .32))),
    Layout("bloody-forbidden-ring", "血色禁地中心环形山", "ring-earth",
           ("ep011-bloody-forbidden-ring-map", "ep013-bloody-forbidden-mist", "ep014-bloody-forbidden-log-ravine"),
           "剧情地图中的环山、中心区的冷色岩隘与迷雾、裂谷上的紫花巨木",
           "地图给出环山轮廓，实景只给局部。山环缺口位置、地面入谷路线、跨木后的内环岩台与榫接尺度为自由补全",
           ((0, -29, 0), (0, -23, 0), (.24, -17, 0), (.3, -11, 0), (2.4, -7, 0),
            (4.8, -3.5, .08), (8.4, 2, .13), (10, 5, .12), (9, 9.5, .1), (5.2, 12, .1), (0, 12, .15)),
           ("Solid_MossyLogCrossing",)),
)
STAR_SEA_LANDMARKS = (
    Layout("ice-fire-trial", "虚天殿冰火道入口石庭", "scoria", ("ice-fire-trial-ep103",),
           "裂石铺面、残柱石庭、玄晶道蓝白光幕与熔岩路橙红热流",
           "两个入口用同一试制石庭串联，左右顺序、距离、出口和随机传送规则保留为自由推演"),
    Layout("spirit-abyss", "灵渊之地枯林入口", "waste", ("spirit-abyss-ep096",),
           "灰雾、细长峭峰、枯枝、断石尖刺和碎石小路",
           "林地宽度、远山排布与后续桥段连接关系采用自由补景"),
)
STAR_SEA_PORTS = (
    Layout("coastal-mountain-port", "魁星岛港口局部", "sand", ("coastal-mountain-port-ep064",),
           "青碧近海、伸出海岸的石码头、帆船、巷道灯柱、拱廊街宅和山上多重檐",
           "魁星岛由第 064 集画内题字与邻接抵达段组合定名，码头专名未知。背面码头与山道为自由布局"),
    Layout("celestial-city-watergate", "天星城悬瀑水门", "granite", ("celestial-city-waterfall-main-gate-ep074",),
           "湾中浅色巨门、蓝色光幕、深檐门塔、岩壁侧瀑、高桥和高处光柱",
           "64 米局部按近景尺度重排港湾和上层山城。第 074 集说明城内可飞、居住随修为分层，完整圣山与门后街道尚待搭建"),
)
SACRED_MOUNTAIN = (
    Layout("celestial-sacred-mountain", "天星城圣山三层巡游段", "granite",
           ("ep074-celestial-sacred-mountain",),
           "第 074 集的山脚港市、半山居住区和悬崖水瀑、崖边蓝光塔与跨峰石桥",
           "原片称天星城共八十一层且城内不限飞。此地块把低、中、高三段压缩为可走场景，坡道朝向、桥路连接和标高属自由补景，高台不标为双圣住所",
           ((0, -28, 0), (0, -19, .12), (0, -12, .28), (4, -5, .78), (10, -1, 1.62),
            (15, 4, 2.64), (15, 12, 4.02), (11, 19, 5.50), (2, 19, 5.50), (-8, 19, 5.50),
            (-14, 19, 5.50), (-18, 15, 6.16), (-21, 12, 6.16)),
           ("Solid_SacredQuayWalk", "Solid_SacredResidentialWalk", "Solid_SacredBridgeWalk", "Solid_SacredHighWalk"),
           ((0, -24, 3), (0, -12, 6), (1, 2, 8.5), (0, 13, 12.0), (-7, 20, 15.6), (-14, 13, 16.3))),
)
XUTIAN_PALACE = (
    Layout("xutian-inner-hall", "虚天殿内殿冰封取鼎台", "palace-ice-stone", ("ep116-xutian-inner-hall",),
           "第 116 集露天冰雾、断裂高石柱、冰覆盖的圆形台坑和短阶。乾蓝冰焰被围束后，虚天鼎从台中升起并缩至掌前。",
           "原片大多是腾空镜头。接缝前路、坑沿连通通道、可走宽度、断柱背面和机关重播位置按自由视角补全。",
           ((0, -28, 0), (0, -22, .06), (0, -17, .20), (0, -12, .96), (0, -9.7, 1.07),
            (5.6, -8.4, 1.08), (10.0, -6.0, 1.08), (12.4, -.9, 1.08), (12.1, 5.4, 1.08),
            (9.3, 9.5, 1.08), (5.6, 11.7, 1.08), (0, 12.3, 1.08)),
           ("Solid_XutianApproach", "Solid_XutianIceStairs", "Solid_XutianRingWalk")),
)
MULAN_LANDMARKS = (
    Layout("luoyun-seclusion-cave", "落云宗药园闭关洞府", "granite", ("luoyun-nascent-soul-ep156",),
           "蓝灰水池、刻纹圆台、两旁水瀑、池沿石灯与岩后青色植物",
           "试制包含洞内水庭和外部天兆预览，二者空间关系与步行接入为自由补景，山头未采用小说命名"),
    Layout("huanglong-formation", "黄龙山先锋入阵局部", "swamp", ("huanglong-formation-ep192", "huanglong-vanguard-ep193"),
           "阴绿色山地雾、多个金色圆形阵点和橙红火路",
           "阵点数量、火路走势与通行路线为试制布局，阵法玩法及战斗过程留到实机验证"),
)
LUOYUN_BREAKTHROUGH = (
    Layout("luoyun-breakthrough", "落云宗药园结婴洞府", "luoyun-earth", ("ep156-luoyun-breakthrough",),
           "第 156 集的药垄和木庐、岩拱与双水帘、环水刻纹石台、青柱横环及向上开散的青绿光枝、小元婴。",
           "不同分镜用步道相连，洞口朝向、踏石、绝对尺度、触发操作和独立回放机位为自由补全。",
           ((0, -28, 0), (0, -20, .03), (0, -13, .05), (0, -6, .06), (0, -1.0, .06),
            (0, 1.1, .19), (0, 4.4, .35), (0, 6.2, .472), (0, 8.5, .472), (0, 10.4, .472)),
           ("Solid_LuoyunGardenPath", "Solid_CaveAccessSteppingStones", "Solid_MeditationDais")),
)
HUANGLONG_DEFENSE = (
    Layout("huanglong-defense", "黄龙山边关阵区", "border-earth",
           ("huanglong-formation-ep192", "cloud-ravine-bridge-ep192", "huanglong-vanguard-ep193",
            "huanglong-beam-tower-ep193", "qianyin-array-disc-ep193", "ep194-huanglong-shield"),
           "云崖直栏长桥、绿雾石垣和山隘、金圈阵点、橙色火线、双层方塔顶部蓝柱和蓝色屏障。",
           "原片给出离散机位。长桥与阵区归并、桥台宽度、可走路线、阵盘安放、阵塔联动和启闭机制为自由补全。",
           ((0, -28, 0), (0, -24, .06), (0, -18, .36), (0, -14, .49), (0, -6, .49), (0, -3, .65),
            (1.9, -.4, .65), (0, 1.5, .65), (0, 6.5, .65), (0, 12.6, .65), (0, 21, .65)),
           ("Solid_HuanglongApproach", "Solid_HuanglongBridge", "Solid_HuanglongCourt")),
)
YAN_FORTRESS_ROUTE = (
    Layout("yan-fortress-route", "燕家堡城门临河坊市", "yan-earth",
           ("yan-clan-fortress-ep018", "yan-fortress-day-market-ep020"),
           "第 018 集灯笼摊街、临水木桥、层叠楼阁和高墙城楼；第 020 集开阔石板坊市、青瓦、棚屋、垛口及红帷。",
           "夜景与日景使用同一可走地块。完整路序、门内外关系、河道位置、后巷进深、桥面坡度与绝对尺寸按自由补全。",
           ((0, -28, 0), (0, -23, .12), (0, -18, .31), (0, -13, .48), (0, -10, .61),
            (0, -7, 1.02), (0, -4, 1.19), (0, -1, 1.05), (0, 2, .78), (0, 6, .78),
            (0, 11, .78), (3.4, 14, .78), (3.4, 19, .78), (0, 20.8, .78)),
           ("Solid_YanGateRoad", "Solid_YanTimberBridge", "Solid_YanMarketCourt")),
)
GROUPS = (
    ("biomes", BIOMES, KIT_PATH, "biomes"),
    ("landmarks", LANDMARKS, LANDMARK_PATH, "landmarks"),
    ("tiannan-core", TIANNAN_CORE_LANDMARKS, TIANNAN_CORE_PATH, "landmarks"),
    ("star-sea", STAR_SEA_LANDMARKS, STAR_SEA_PATH, "landmarks"),
    ("star-sea-ports", STAR_SEA_PORTS, STAR_SEA_PATH / "ports", "landmarks"),
    ("sacred-mountain", SACRED_MOUNTAIN, SACRED_MOUNTAIN_PATH, "landmarks"),
    ("xutian-palace", XUTIAN_PALACE, XUTIAN_PALACE_PATH, "landmarks"),
    ("mulan", MULAN_LANDMARKS, MULAN_PATH, "landmarks"),
    ("luoyun-breakthrough", LUOYUN_BREAKTHROUGH, LUOYUN_BREAKTHROUGH_PATH, "landmarks"),
    ("huanglong-defense", HUANGLONG_DEFENSE, HUANGLONG_DEFENSE_PATH, "landmarks"),
    ("yan-fortress-route", YAN_FORTRESS_ROUTE, YAN_FORTRESS_PATH, "landmarks"),
)
PALETTE = {
    "moss": ((.20, .27, .12), .86, "earth"), "earth": ((.28, .21, .15), .93, "earth"),
    "swamp": ((.17, .22, .11), .94, "earth"), "ash": ((.22, .15, .10), .92, "earth"),
    "sand": ((.54, .44, .26), .88, "earth"), "waste": ((.24, .22, .25), .94, "earth"),
    "granite": ((.36, .38, .38), .85, "stone"), "scoria": ((.16, .16, .21), .86, "stone"),
    "pavers": ((.44, .40, .34), .81, "brick"), "wall": ((.43, .45, .45), .88, "brick"),
    "plaster": ((.64, .55, .41), .91, "stone"), "ink": ((.075, .062, .045), .88, "stone"),
    "wood": ((.27, .105, .057), .75, "wood"), "red": ((.38, .127, .077), .68, "wood"),
    "charcoal": ((.07, .055, .047), .95, "wood"), "roof": ((.09, .17, .20), .49, "roof"),
    "gold": ((.60, .39, .12), .54, "wood"), "lantern": ((.95, .48, .16), .71, "plain"),
    "field": ((.34, .30, .10), .91, "earth"), "maple": ((.49, .24, .07), .86, "earth"),
    "reed": ((.27, .30, .09), .93, "wood"), "cloth": ((.55, .29, .18), .98, "cloth"),
    "limestone": ((.55, .47, .33), .87, "stone"), "inlay": ((.10, .39, .46), .52, "stone"),
    "ice": ((.30, .60, .66), .24, "ice"), "water": ((.06, .29, .36), .22, "water"),
    "bog": ((.12, .23, .15), .27, "water"), "lava": ((.94, .23, .048), .62, "lava"),
    "glow": ((.32, .55, .48), .63, "plain"),
    "frost": ((.51, .74, .87), .35, "ice"), "coldlight": ((.43, .80, .98), .38, "ice"),
    "lightstream": ((.20, .76, .87), .50, "plain"),
    "basalt": ((.19, .21, .23), .91, "stone"),
    "stage": ((.32, .45, .51), .43, "stone"), "carving": ((.15, .24, .26), .58, "stone"),
    "formation": ((.91, .52, .13), .48, "plain"), "ember": ((.98, .41, .055), .55, "lava"),
    "cascade": ((.62, .81, .86), .29, "water"),
    "auburn": ((.35, .092, .052), .78, "wood"),
    "night-tiles": ((.10, .15, .17), .65, "roof"),
    "green-cloth": ((.18, .30, .27), .94, "cloth"),
    "wine-cloth": ((.38, .14, .13), .89, "cloth"),
    "cotton": ((.60, .50, .33), .94, "cloth"),
    "herbs": ((.32, .46, .095), .88, "earth"),
    "herbsoil": ((.30, .24, .105), .96, "earth"),
    "pottery": ((.43, .29, .19), .62, "stone"),
    "paper-window": ((.92, .61, .27), .76, "plain"),
    "riverstone": ((.30, .27, .23), .92, "stone"),
    "ring-earth": ((.145, .181, .157), .91, "earth"),
    "ring-shale": ((.235, .265, .29), .86, "shale"),
    "wet-moss": ((.12, .22, .135), .84, "earth"),
    "fallen-bark": ((.23, .18, .115), .86, "wood"),
    "violet-herbs": ((.48, .17, .68), .66, "plain"),
    "palace-ice-stone": ((.29, .40, .48), .73, "shale"),
    "palace-cut-stone": ((.19, .24, .29), .84, "brick"),
    "palace-frost": ((.62, .77, .84), .51, "ice"),
    "palace-crystal": ((.13, .59, .83), .31, "ice"),
    "palace-trim": ((.27, .49, .55), .61, "stone"),
    "palace-cracks": ((.048, .091, .15), .84, "shale"),
    "luoyun-earth": ((.16, .23, .14), .92, "earth"),
    "luoyun-wet-rock": ((.14, .19, .21), .74, "shale"),
    "luoyun-moss": ((.24, .35, .16), .89, "earth"),
    "luoyun-forage": ((.35, .43, .13), .91, "earth"),
    "luoyun-thatch": ((.43, .30, .13), .91, "shale"),
    "border-earth": ((.15, .22, .19), .94, "earth"),
    "border-dark": ((.14, .21, .24), .85, "shale"),
    "border-slate": ((.21, .29, .31), .72, "stone"),
    "border-carved": ((.27, .36, .36), .78, "stone"),
    "border-bronze": ((.47, .35, .18), .62, "wood"),
    "yan-earth": ((.27, .24, .19), .91, "earth"),
    "yan-ashlar": ((.38, .35, .30), .87, "brick"),
    "yan-slate": ((.29, .29, .25), .78, "stone"),
    "yan-river": ((.095, .25, .28), .27, "water"),
    "yan-lamp-glass": ((.93, .64, .25), .68, "plain"),
    "yan-aged-timber": ((.18, .076, .044), .82, "wood"),
    "yan-lacquer": ((.39, .132, .067), .65, "wood"),
    "yan-brass": ((.52, .33, .16), .58, "wood"),
    "yan-lime": ((.40, .36, .29), .89, "stone"),
    "yan-eaves": ((.105, .225, .235), .53, "roof"),
}
SEEDS = {layout.id: 903 + index * 791 for index, layout in enumerate(
    (*BIOMES, *LANDMARKS, *STAR_SEA_LANDMARKS, *MULAN_LANDMARKS, *STAR_SEA_PORTS, *TIANNAN_CORE_LANDMARKS,
     *SACRED_MOUNTAIN, *XUTIAN_PALACE, *LUOYUN_BREAKTHROUGH, *HUANGLONG_DEFENSE, *YAN_FORTRESS_ROUTE))}
EMISSION = {"lantern": .85, "lava": 1.5, "glow": .30, "coldlight": 1.75,
            "lightstream": 1.8, "formation": .98, "ember": 2.5, "paper-window": .67, "violet-herbs": .28,
            "palace-crystal": .68}


def ring_basin_height(x, y):
    # 裂谷在过木处留出可读高差，南北地块边缘仍由原来的渐退规则精确压平。
    trough_y = -.55 + .34 * math.sin(x * .42)
    trough = 2.68 * math.exp(-((y - trough_y) / 1.55) ** 4)
    fade = max(0, min(1, (13.5 - abs(x)) / 4))
    terrain = .075 * math.sin(.45 * x + .24 * y) + .06 * math.cos(.50 * y)
    return terrain - fade * trough


def terrain_height(tile, x, y):
    fade_x = max(0, min(1, (TILE_RADIUS - abs(x)) / 7))
    fade_y = max(0, min(1, (TILE_RADIUS - abs(y)) / 7))
    if tile == "bloody-forbidden-ring":
        return ring_basin_height(x, y) * fade_x * fade_y
    if tile == "xutian-inner-hall":
        radius = math.hypot(.88 * x, y - 1.6)
        basin = max(0, min(1, (11.6 - radius) / 3.3))
        texture = .19 * math.sin(x * .79 + y * .56) * min(1, abs(x) / 5)
        return (texture - 4.65 * basin) * fade_x * fade_y
    if tile == "huanglong-defense":
        ravine = 5.3 * math.exp(-((y + 11.2 + .11 * x) / 4.06) ** 4)
        sides = .64 * math.sin(x * .79 + y * .48) * min(1, max(0, (abs(x) - 2.3) / 7))
        return (sides - ravine) * fade_x * fade_y
    if tile == "yan-fortress-route":
        canal = 2.75 * math.exp(-((y + 4.75 - .05 * x) / 4.0) ** 4)
        rise = .34 * math.sin(x * .54 + y * .27) * min(1, max(0, (abs(x) - 3) / 5.3))
        return (rise - canal) * fade_x * fade_y
    lane_width = max(0, min(1, (abs(x) - 2.7) / 4.5))
    rolling = .27 * math.sin(x * .28 + y * .15) + .23 * math.cos(y * .29 - x * .12)
    if tile in ("pine-valley", "hundred-herb-garden", "holy-mountain", "yellow-maple-terrace"):
        rolling += 2.0 * (abs(x) / TILE_RADIUS) ** 1.15
    if tile == "star-sea":
        rolling += 1.6 * math.sin(x * .14 + y * .12) - .8
    elif tile in ("forbidden-swamp", "nether-wastes"):
        rolling -= .6 + .45 * math.sin(y * .17)
    elevation = rolling * lane_width
    if tile in ("luoyun-seclusion-cave", "luoyun-breakthrough"):
        basin = math.hypot(x, y - 10.4)
        elevation -= 1.04 * max(0, min(1, (12 - basin) / 2.7))
    if tile in ("coastal-mountain-port", "celestial-city-watergate", "celestial-sacred-mountain"):
        coast = max(0, min(1, (9.5 - y) / 4.3))
        elevation -= coast * min(1, max(0, (abs(x) - 2.8) / 2.3)) * 1.43
        if tile != "celestial-sacred-mountain":
            elevation += (1 - coast) * lane_width * .77
    if tile == "tainan-market":
        center_ramp = .42 * max(0, min(1, (y + 22) / 14.0))
        elevation += center_ramp
    return elevation * fade_x * fade_y


def boundary_heights(tile):
    coordinates = [(-TILE_RADIUS + 2 * TILE_RADIUS * index / GRID) for index in range(GRID + 1)]
    return [[terrain_height(tile, x, y) for x, y in positions] for positions in (
        [(x, -TILE_RADIUS) for x in coordinates], [(x, TILE_RADIUS) for x in coordinates],
        [(-TILE_RADIUS, y) for y in coordinates], [(TILE_RADIUS, y) for y in coordinates],
    )]


def texture_image(label, rgb, linear=False):
    size, width, _ = rgb.shape
    image = bpy.data.images.new(label, width, size, alpha=False)
    if linear:
        image.colorspace_settings.name = "Non-Color"
    image.pixels.foreach_set(np.concatenate((rgb.astype(np.float32), np.ones((size, width, 1), np.float32)), axis=2).ravel())
    image.pack()
    return image


def pbr_material(name, color, roughness, pattern):
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    material.diffuse_color = (*color, 1)
    tree = material.node_tree
    surface = tree.nodes.get("Principled BSDF")
    phase = np.arange(128, dtype=float) * (math.tau / 128)
    x, y = np.meshgrid(phase, phase)
    low = np.sin(3 * x + y) + .7 * np.cos(2 * x - 5 * y) + .48 * np.sin(7 * x + 9 * y)
    detail = np.cos(31 * x - 9 * y) + np.sin(22 * x + 31 * y) + .7 * np.cos(43 * x + 16 * y)
    height = .48 + .073 * low + .018 * detail
    if pattern == "brick":
        row_count = 4
        row = np.floor(y / math.tau * row_count)
        mortar = (np.cos(row_count * y) > .969) | (np.cos(x * 3 + np.pi * (row % 2)) > .983)
        height -= mortar * .26
    elif pattern == "shale":
        bedding = np.cos(10 * y + .52 * np.sin(4 * x) + low * .66)
        flake = np.cos(21 * x + 2 * y + low * .73)
        height += .096 * bedding - .078 * (bedding > .89) + .034 * flake
    elif pattern == "wood":
        height += .065 * np.cos(28 * x + 1.3 * low) + .055 * np.cos(9 * x + low)
    elif pattern == "roof":
        height += .13 * np.cos(18 * x) - .099 * (np.cos(10 * y) > .95)
    elif pattern == "water":
        height += .10 * np.sin(15 * x + 6 * y + low)
    elif pattern in ("ice", "lava"):
        height -= .13 * (np.abs(np.sin(6 * x + 3 * y + low)) < .12)
    elif pattern == "cloth":
        height += .021 * np.sin(43 * x) * np.cos(39 * y)
    factor = .84 + .34 * height + .027 * detail
    base = (factor[:, :, None] * np.asarray(color)).clip(0, 1)
    dx = (np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)) / 2
    dy = (np.roll(height, -1, axis=0) - np.roll(height, 1, axis=0)) / 2
    normals = np.stack((-2.0 * dx, -2.0 * dy, np.ones_like(dx)), axis=-1)
    normals /= np.linalg.norm(normals, axis=-1, keepdims=True)
    metallic_roughness = np.stack((np.ones_like(x), (roughness + (height - .5) * .13).clip(.1, .98), np.full_like(x, .08 if name == "gold" else 0)), axis=-1)

    def linked_texture(label, values, linear):
        node = tree.nodes.new("ShaderNodeTexImage")
        node.image = texture_image(f"{name}-{label}", values, linear)
        return node.outputs["Color"]

    tree.links.new(linked_texture("BaseColor", base, False), surface.inputs["Base Color"])
    normal = tree.nodes.new("ShaderNodeNormalMap")
    tree.links.new(linked_texture("Normal", normals * .5 + .5, True), normal.inputs["Color"])
    tree.links.new(normal.outputs["Normal"], surface.inputs["Normal"])
    channels = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(linked_texture("MetalRough", metallic_roughness, True), channels.inputs["Color"])
    tree.links.new(channels.outputs["Green"], surface.inputs["Roughness"])
    tree.links.new(channels.outputs["Blue"], surface.inputs["Metallic"])
    if name in EMISSION:
        surface.inputs["Emission Color"].default_value = (*color, 1)
        surface.inputs["Emission Strength"].default_value = EMISSION[name]
    return material


class MeshBatch:
    def __init__(self, name):
        self.name = name
        self.vertices = []
        self.faces = []

    def add(self, vertices, faces):
        shift = len(self.vertices)
        self.vertices.extend(vertices)
        self.faces.extend(tuple(v + shift for v in face) for face in faces)

    def box(self, center, size, angle=0.0, pitch=0.0):
        def point(x, y, z):
            x, z = x * math.cos(pitch) + z * math.sin(pitch), z * math.cos(pitch) - x * math.sin(pitch)
            return (center[0] + x * math.cos(angle) - y * math.sin(angle),
                    center[1] + x * math.sin(angle) + y * math.cos(angle), center[2] + z)
        a, b, c = (value / 2 for value in size)
        vertices = [point(x, y, z) for z in (-c, c) for x, y in ((-a, -b), (a, -b), (a, b), (-a, b))]
        self.add(vertices, ((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)))

    def beam(self, first, last, width, depth):
        midpoint = tuple((a + b) / 2 for a, b in zip(first, last, strict=True))
        dx, dy, dz = (b - a for a, b in zip(first, last, strict=True))
        self.box(midpoint, (math.sqrt(dx * dx + dy * dy + dz * dz), width, depth),
                 math.atan2(dy, dx), -math.atan2(dz, math.hypot(dx, dy)))

    def ring_prism(self, center, points, depth):
        x, y, z = center
        vertices = [(x + px, y + py, z + layer * depth) for layer in (0, 1) for px, py in points]
        n = len(points)
        faces = [tuple(reversed(range(n))), tuple(range(n, 2 * n))]
        faces.extend((i, (i + 1) % n, (i + 1) % n + n, i + n) for i in range(n))
        self.add(vertices, faces)

    def cylinder(self, center, radius, depth, count=10, phase=0):
        self.ring_prism(center, [(radius * math.cos(i * math.tau / count + phase), radius * math.sin(i * math.tau / count + phase)) for i in range(count)], depth)

    def loft(self, rings):
        count = len(rings[0])
        faces = [tuple(reversed(range(count))), tuple(range((len(rings) - 1) * count, len(rings) * count))]
        for first in range(0, (len(rings) - 1) * count, count):
            for j in range(count):
                i, k = first + j, first + (j + 1) % count
                faces.append((i, k, k + count, i + count))
        self.add([p for ring in rings for p in ring], faces)

    def roof(self, center, width, depth, rise):
        x, y, z = center
        rings = []
        for index in range(11):
            slope = (index - 5) / 5
            along = y + slope * depth / 2
            altitude = z + rise * (1 - abs(slope) ** .72)
            out = width / 2 * (.83 + .17 * abs(slope) ** 5)
            flare = .42 * abs(slope) ** 2
            # 每段都是同一封闭薄壳，沿正脊至挑檐连续起伏。
            crest = [(x - out, along, altitude + flare),
                     (x - .70 * out, along, altitude + .23 * flare),
                     (x, along, altitude), (x + .70 * out, along, altitude + .23 * flare),
                     (x + out, along, altitude + flare)]
            rings.append(crest + [(vx, vy, vz - .19) for vx, vy, vz in reversed(crest)])
        self.loft(rings)

    def arch(self, center, span, width, height, depth=.34):
        x, y, z = center
        rings = []
        for j in range(21):
            t = (j - 10) / 10
            xx = x + t * span / 2
            top = z + height * (1 - t * t)
            rings.append([(xx, y - width / 2, top - depth), (xx, y + width / 2, top - depth),
                          (xx, y + width / 2, top), (xx, y - width / 2, top)])
        self.loft(rings)

    def finish(self, material):
        mesh = bpy.data.meshes.new(self.name)
        mesh.from_pydata(self.vertices, (), self.faces)
        bm = bmesh.new()
        try:
            bm.from_mesh(mesh)
            bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
            bm.to_mesh(mesh)
        finally:
            bm.free()
        mesh.update()
        mesh.materials.append(material)
        uv = mesh.uv_layers.new()
        for face in mesh.polygons:
            normal_axis = max(range(3), key=lambda axis: abs(face.normal[axis]))
            u, v = (axis for axis in range(3) if axis != normal_axis)
            for loop_index in face.loop_indices:
                vertex = mesh.vertices[mesh.loops[loop_index].vertex_index].co
                uv.uv[loop_index].vector = (vertex[u] * .56, vertex[v] * .56)
        obj = bpy.data.objects.new(self.name, mesh)
        bpy.context.collection.objects.link(obj)
        return obj


class TileScene:
    def __init__(self, layout):
        self.layout = layout
        self.random = random.Random(SEEDS[layout.id])
        self.batches = {}
        self.sources = {}
        self.instances = 0

    def batch(self, label, material, solid=True):
        key = (label, material, solid)
        if key not in self.batches:
            self.batches[key] = MeshBatch(("Solid_" if solid else "") + label)
        return self.batches[key]

    def level(self, x, y):
        return terrain_height(self.layout.id, x, y)

    def finish(self):
        materials = {}
        for (_, name, _), mesh in self.batches.items():
            if name not in materials:
                materials[name] = pbr_material(name, *PALETTE[name])
            mesh.finish(materials[name])

    def instance(self, source, x, y, width=1, height=None, elevation=None, solid=True):
        if source not in self.sources:
            path = BENCHMARKS / source / "lods/LOD2.glb"
            before = set(bpy.context.scene.objects)
            bpy.ops.import_scene.gltf(filepath=str(path), disable_bone_shape=True)
            imported = set(bpy.context.scene.objects) - before
            shapes = []
            for obj in sorted(imported, key=lambda obj: obj.name):
                if obj.type == "MESH":
                    data = obj.data.copy()
                    data.transform(obj.matrix_world)
                    shapes.append(data)
            for obj in imported:
                bpy.data.objects.remove(obj, do_unlink=True)
            if not shapes:
                raise ValueError(f"复用来源没有可摆放的网格：{path}")
            self.sources[source] = shapes
        self.instances += 1
        name = ("Solid_" if solid else "") + f"{source}_{self.instances:02d}"
        ground = self.level(x, y) if elevation is None else elevation
        rotation = self.random.uniform(-math.pi, math.pi)
        for data in self.sources[source]:
            obj = bpy.data.objects.new(name, data)
            bpy.context.collection.objects.link(obj)
            obj.location = (x, y, ground - .07)
            obj.rotation_euler.z = rotation
            obj.scale = (width, width, width if height is None else height)


def terrain(scene):
    layer = scene.batch("Terrain", scene.layout.ground)
    side = GRID + 1
    step = 2 * TILE_RADIUS / GRID
    coordinates = [index * step - TILE_RADIUS for index in range(side)]
    vertices = [(x, y, scene.level(x, y)) for y in coordinates for x in coordinates]
    faces = []
    for row in range(GRID):
        for col in range(GRID):
            a = row * side + col
            faces.append((a, a + 1, a + side + 1, a + side))
    boundary = [*range(GRID), *(row * side + GRID for row in range(GRID)),
                *(GRID * side + col for col in range(GRID, 0, -1)),
                *(row * side for row in range(GRID, 0, -1))]
    inset = len(vertices)
    vertices.extend((x, y, -4) for x, y, _ in (vertices[index] for index in boundary))
    vertices.append((0, 0, -4))
    for pos, point in enumerate(boundary):
        next_pos = (pos + 1) % len(boundary)
        faces.append((point, inset + pos, inset + next_pos, boundary[next_pos]))
        faces.append((inset + pos, len(vertices) - 1, inset + next_pos))
    layer.add(vertices, faces)


def road(scene, length=19):
    roadbed = scene.batch("RoadPaving", "pavers", solid=False)
    for y in range(-26, -26 + length, 2):
        for x in (-1.32, 0, 1.32):
            offset = scene.random.uniform(-.06, .06)
            roadbed.box((x + offset, y, -.085), (1.21, 1.91, .193))


def pines(scene, locations):
    trunks = scene.batch("TreeTrunks", "wood")
    for x, y, width, height in locations:
        scene.instance("Pine", x, y, width, height, solid=False)
        trunks.cylinder((x, y, scene.level(x, y) - .09), .23 * width, 2.15 * height, 7)


def rocks(scene, locations):
    for x, y, width, height in locations:
        scene.instance("RidgeRock", x, y, width, height)


def rocksides(scene, positions, bounds=(.45, 1.2)):
    rocks(scene, [(x, y, scene.random.uniform(*bounds), scene.random.uniform(*bounds)) for x, y in positions])


def hall(scene, x, y, ground, width, depth, floors=1, enclosure=True):
    civic = scene.batch("HallStone", "wall")
    wood = scene.batch("HallTimber", "red")
    panels = scene.batch("HallPanels", "plaster")
    roof = scene.batch("HallRoofs", "roof")
    trim = scene.batch("HallRidges", "gold", solid=False)
    civic.box((x, y, ground - .17), (width + .6, depth + .5, .48))
    for level in range(floors):
        elevation = ground + .08 + level * 2.72
        span, run = width * .81 ** level, depth * .84 ** level
        for a in (-.47, -.15, .15, .47):
            for b in (-.43, .38):
                wood.box((x + span * a, y + run * b, elevation + 1.27), (.23, .29, 2.42))
        for b in (-.47, .43):
            wood.box((x, y + run * b, elevation + 2.41), (span, .255, .28))
        for a in (-.46, .45):
            wood.box((x + span * a, y, elevation + 2.27), (.29, run, .27))
        if enclosure:
            panels.box((x, y + .31 * run, elevation + 1.22), (span * .91, .24, 2.10))
            for a in (-.45, .44):
                panels.box((x + span * a, y + .10 * run, elevation + 1.20), (.18, run * .53, 2.06))
        roof.roof((x, y, elevation + 2.61), span * 1.24, run * 1.43, span * .175)
        trim.beam((x - .47 * span, y, elevation + 2.71 + .175 * span),
                  (x + .47 * span, y, elevation + 2.71 + .175 * span), .13, .15)


def lantern(scene, x, y, height):
    bulbs = scene.batch("MarketLanterns", "lantern", solid=False)
    trim = scene.batch("LanternTrim", "gold", solid=False)
    bulbs.cylinder((x, y, height), .225, .36, 12, .16)
    for z in (height - .03, height + .375):
        trim.cylinder((x, y, z), .19, .041, 9)
    trim.cylinder((x, y, height + .39), .032, .28, 6)


def market(scene, x, y, z):
    stalls = scene.batch("MarketStallTimber", "wood")
    cloth = scene.batch("MarketAwnings", "cloth", solid=False)
    stalls.box((x, y, z + .74), (2.63, 1.15, .18))
    for a, b in ((-1, -1), (-1, 1), (1, -1), (1, 1)):
        stalls.box((x + a * 1.28, y + b * .54, z + .43), (.13, .13, .96))
    for a in (-1, 1):
        stalls.box((x + a * 1.31, y + .38, z + 1.40), (.13, .13, 2.58))
    cloth.roof((x, y - .13, z + 2.60), 3.13, 1.81, .45)
    lantern(scene, x + .93, y - .76, z + 2.04)


def fortress(scene):
    road(scene)
    canal = scene.batch("MarketCanal", "water", solid=False)
    masonry = scene.batch("FortressWalls", "wall")
    deck = scene.batch("BridgeDeck", "pavers")
    rail = scene.batch("BridgeRailings", "red")
    canal.box((0, 4, .048), (35, 5.22, .081))
    for y in (1.1, 6.8):
        masonry.box((0, y, -.35), (35.2, .46, .93))
    for x in (-9.1, 0, 9.1):
        span = 9.25 if x == 0 else 9.0
        # 先用水平拱函数成形，再绕中心转九十度过渠。
        bridge = MeshBatch("BridgeSpan")
        bridge.arch((0, 0, .23), span, 3.15, 1.63)
        deck.add([(x - vy, 4 + vx, z) for vx, vy, z in bridge.vertices], bridge.faces)
        for direction in (-1, 1):
            for index in range(9):
                u = (index - 4) / 4
                z = .23 + 1.63 * (1 - u * u)
                rail.box((x + direction * 1.52, 4 + u * 3.84, z + .39), (.16, .19, .85))
                if index:
                    previous = (index - 5) / 4
                    last = .23 + 1.63 * (1 - previous * previous)
                    rail.beam((x + direction * 1.52, 4 + previous * 3.84, last + .79),
                              (x + direction * 1.52, 4 + u * 3.84, z + .79), .15, .15)
    for flank in (-1, 1):
        for y in (-11.7, -7.0, -2.0):
            market(scene, flank * (4.5 + .55 * scene.random.random()), y, -.02)
        hall(scene, flank * 8.7, -5.3, .40, 5.48, 5.10, 2)
        hall(scene, flank * 14.0, 1.2, .98, 6.85, 6.12, 2)
        hall(scene, flank * 12.7, 10.1, 1.54, 6.51, 5.6, 2)
        hall(scene, flank * 5.7, 11.72, 2.0, 4.5, 4.2, enclosure=False)
        for x in (4.3, 7.1):
            lantern(scene, flank * x, 10.1, 4.02)
        masonry.box((13.91 * flank, 21.54, 1.86), (21.96, 2.52, 5.19))
        for x in range(4, 25, 2):
            masonry.box((x * flank, 21.56, 4.64), (1.10, 2.15, .92))
        hall(scene, flank * 22.0, 21.5, 5.05, 5.49, 4.75, 1)
    hall(scene, 0, 21.08, 4.79, 8.56, 5.69, 2)
    full_stairway = scene.layout.id == "yan-clan-fortress"
    stairs = 17 if full_stairway else 9
    tread = .63 if full_stairway else 1
    rise = .282 if full_stairway else .22
    foot = 8.30 if full_stairway else 10
    for index in range(stairs):
        stair_z = .21 + index * rise
        masonry.box((0, foot + index * tread, stair_z / 2 - .19), (4.17, tread + .01, stair_z + .39))
    ridge_positions = [(-24, -7), (-26, 9), (23, -11), (25, 7), (26, 22), (-27, 22)]
    rocksides(scene, ridge_positions, (.8, 1.9))


def pine_valley(scene):
    road(scene)
    locations = [(sign * (5.7 + ((index * 7) % 21)), -25 + index * 3.87,
                  .75 + .45 * scene.random.random(), 1.0 + .70 * scene.random.random())
                 for sign in (-1, 1) for index in range(15)]
    pines(scene, locations)
    rocksides(scene, [(-10, -14), (7, -5), (-15, 4), (14, 9), (-20, 21), (19, 23)], (1.0, 2.2))
    hall(scene, -8, 3.0, scene.level(-8, 3.0) + .27, 4, 4.8, enclosure=False)


def swamp(scene):
    bog = scene.batch("BogPools", "bog", solid=False)
    for x, y, width, depth in ((-14, -8, 18, 28), (16, -4, 17, 28), (7, 20, 35, 15)):
        bog.box((x, y, -.18), (width, depth, .10))
    planks = scene.batch("RaisedTimberWalkway", "wood")
    for y in range(2, 20):
        planks.box((0, y, .194), (2.35 + .04 * (y % 3), .94, .28))
    rocksides(scene, [(-9, 16), (9, 19), (-11, 23), (10, 24), (-16, 13), (17, 16)], (.9, 2.25))
    arch = scene.batch("LimestoneOverhang", "granite")
    arch.arch((0, 21, 3.52), 15.9, 6.1, 3.5, 1.72)
    reeds = scene.batch("BogReeds", "reed", solid=False)
    for _ in range(104):
        x = scene.random.choice((-1, 1)) * scene.random.uniform(4.4, 23)
        y = scene.random.uniform(-25, 17)
        first = (x, y, max(-.12, scene.level(x, y)))
        for dx in (-.15, .18):
            reeds.beam(first, (x + dx, y + .14, first[2] + scene.random.uniform(.45, 1.2)), .088, .077)


def battlefield(scene):
    wood = scene.batch("FireDamagedBeams", "charcoal")
    ember = scene.batch("EmberPatches", "lava", solid=False)
    rocksides(scene, [(-12, -9), (17, -16), (-15, 2), (17, 19), (20, -6), (-22, 20)], (.6, 1.2))
    for index in range(19):
        x = scene.random.choice((-1, 1)) * scene.random.uniform(4.8, 25)
        y = -21.5 + index * 2.6
        z = scene.level(x, y)
        max_height = scene.random.uniform(1.4, 4.1)
        wood.beam((x, y, z), (x + .91, y + .47, z + max_height), .27, .34)
        wood.beam((x + .81, y + .50, z + max_height - .4), (x + 2.1, y + 2.2, z + max_height - .8), .16, .20)
        wood.beam((x + 1.6, y + .91, z + .05), (x + 2.9, y + 1.2, z + .38), .26, .22)
        ember.cylinder((x + .49, y + .63, z + .04), .19 + .06 * (index % 4), .065, 7)


def sea(scene):
    water = scene.batch("CoastalWater", "water", solid=False)
    water.box((-16.9, 3, -.30), (27, 52, .17))
    water.box((18.9, 1, -.32), (22.1, 56.1, .18))
    sand = scene.batch("ShoreSandbanks", "sand")
    timber = scene.batch("HarborPier", "wood")
    for index in range(15):
        y = -4 + index * 1.96
        timber.box((0, y, .38), (3.31, 1.86, .22))
        if index % 2 == 0:
            for x in (-1.44, 1.45):
                timber.cylinder((x, y + .17, -.49), .17, 1.51, 7)
    for x, y, size in ((-18, 5, 3.4), (16, 20, 4.2), (-23, 22, 3), (15, -11, 2.9)):
        sand.cylinder((x, y, -.96), size, 1.23, 10, .23)
    rocks(scene, [(-19, 5, 1.7, 2.3), (15, 21, 2, 3.3), (-23, 23, 1.45, 2.4), (16, -10, 1.05, 1.46)])
    hall(scene, 4.3, 16.8, .12, 4.4, 4.2, enclosure=False)


def holy_mountain(scene):
    road(scene)
    ramparts = scene.batch("HighlandRamparts", "wall")
    for x, y, top, width in ((0, 18, 4.5, 14), (-11, 12, 3.5, 9.4), (12, 12.5, 3.8, 10),
                             (-18, 22, 6.15, 8.5), (18, 22, 5.8, 8.7)):
        ramparts.box((x, y, top / 2 - .34), (width, 7.995, top + .72))
        hall(scene, x, y + .27, top, width * .79, 5.55, 2)
    for y in range(1, 15):
        z = .3 + (y - 1) * .307
        ramparts.box((0, y, z / 2 - .45), (6.22, 1.013, z + .92))
    rocksides(scene, [(-22, 2), (23, 8), (-25, 13), (-22, 19), (24, 21), (20, -10)], (1.5, 4.0))


def ice_fire(scene):
    road(scene)
    ice = scene.batch("IceSpires", "ice")
    lava = scene.batch("LavaChannels", "lava", solid=False)
    for x in (-13.6, 13.6):
        lava.box((x, 1.25, .14), (4.37, 29.15, .145))
    temple = scene.batch("ObsidianTempleBase", "scoria")
    temple.box((0, 13.73, .89), (12.2, 10.08, 2.02))
    hall(scene, 0, 13.9, 1.89, 9.2, 7.1, 2)
    for index in range(22):
        x = scene.random.choice((-1, 1)) * scene.random.choice((scene.random.uniform(5.8, 11), scene.random.uniform(17, 25)))
        y = scene.random.uniform(-26, 26)
        z = scene.level(x, y)
        radius = scene.random.uniform(.22, .92)
        height = scene.random.uniform(1.0, 4.55)
        angle = scene.random.uniform(-.98, .98)
        ring = [(radius * math.cos(i * math.tau / 6), radius * math.sin(i * math.tau / 6)) for i in range(6)]
        ice.loft([[(x + shift + a * scale, y + b * scale, z + level) for a, b in ring]
                  for shift, scale, level in ((0, 1, -.20), (.20 * angle, .73, height * .72),
                                               (angle, .10, height))])
    rocksides(scene, [(-22, 11), (-19, 19), (19, 23), (21, 16)], (1.15, 2.5))


def nether(scene):
    pillars = scene.batch("WeatheredBasaltPillars", "scoria")
    lights = scene.batch("MineralGlow", "glow", solid=False)
    fog = scene.batch("MineralPools", "bog", solid=False)
    for x, y in ((-12, -13), (12, 3), (-15, 17), (20, -14)):
        fog.cylinder((x, y, -.16), 5.62, .13, 21, .41)
    for index in range(22):
        x = scene.random.choice((-1, 1)) * scene.random.uniform(4.6, 26)
        y = -24.0 + index * 2.28
        z = scene.level(x, y)
        height = scene.random.uniform(1.6, 7.05)
        radius = scene.random.uniform(.44, 1.10)
        phase = scene.random.uniform(0, 1.2)
        pillars.cylinder((x, y, z - .15), radius, height, 6, phase)
        if index % 3 == 0:
            lights.cylinder((x, y, z + height * .67), radius * 1.025, .109, 6, phase)
    rocksides(scene, [(-16, -8), (12, 17), (-27, 12), (24, 24)], (1.2, 2.9))


def herb_garden(scene):
    road(scene)
    paths = scene.batch("HerbGardenSteps", "pavers")
    for index in range(19):
        x = 2.1 + min(index, 11) * .52
        y = -1.7 + index * 1.02
        z = .27 + index * .234
        paths.box((x, y, z / 2 - .35), (3.93, 1.227, z + .71), -.23 if index < 11 else 0)
    gravel = scene.batch("GardenGravel", "limestone", solid=False)
    retaining = scene.batch("DryStoneRetainingWalls", "limestone")
    brush = scene.batch("GardenGrass", "reed", solid=False)
    fence = scene.batch("GardenBranchFences", "wood")
    for flank in (-1, 1):
        for index in range(11):
            y = -7.3 + index * .75
            position = flank * (2.18 + .16 * math.sin(index))
            radius = scene.random.uniform(.28, .48)
            retaining.cylinder((position, y, -.13), radius, .44 + .042 * index, 6, index * .37)
        for index in range(15):
            x = flank * scene.random.uniform(2.25, 9)
            y = scene.random.uniform(-9, 8)
            z = scene.level(x, y)
            radius = scene.random.uniform(.085, .24)
            gravel.cylinder((x, y, z - .14), radius, .19 + .13 * scene.random.random(), 7, .37 * index)
            for tuft in range(4):
                dx, dy = .11 * math.cos(tuft), .12 * math.sin(tuft)
                brush.beam((x + dx, y + dy, z - .03), (x + dx * 3, y + dy * 3, z + .33 + .042 * tuft), .031, .041)
        for index in range(4):
            x = flank * (3.43 + index * .89)
            y = -.2 + .37 * scene.random.random()
            ground = scene.level(x, y)
            fence.beam((x, y, ground - .12), (x + .16, y + .05, ground + 1.58), .16, .17)
            if index:
                fence.beam((x - .83 * flank, y - .04, ground + .50), (x + .12, y, ground + 1.37), .087, .11)
                fence.beam((x - .72 * flank, y + .08, ground + 1.23), (x + .08, y, ground + .49), .082, .088)
    for x, y, width, height in ((-12, 13, 2.35, 7.8), (-16, 15, 2.95, 9.05), (-21, 21, 2.8, 7.0),
                                (-9, 19, 1.9, 6.3), (16, 17, 1.7, 3.9), (21, 24, 2.48, 6.5)):
        scene.instance("RidgeRock", x, y, width, height)
    water = scene.batch("WaterfallStream", "water", solid=False)
    basin = scene.batch("HerbGardenPool", "bog", solid=False)
    basin.cylinder((-12, 5, .022), 5.1, .12, 28)
    for index in range(8):
        x = -11.36 + index * .185
        y = 8.07 + scene.random.uniform(-.19, .19)
        water.beam((x, y - 1.34, .38), (x + .09, y + .29, 7.82 + scene.random.uniform(-.2, .27)), .159, .08)
    trunks = scene.batch("MapleTrunks", "wood")
    branches = scene.batch("MapleCanopies", "maple", solid=False)
    for x, y, size in ((-8, -8, .93), (7, -5, 1.31), (11, 5, .83), (15, 9, 1.26), (-18, 9, 1.24), (-7, 16, 1.12)):
        z = scene.level(x, y)
        trunks.cylinder((x, y, z-.07), .18 * size, 3.28 * size, 8)
        for direction in range(6):
            angle = direction * math.tau / 6 + scene.random.uniform(-.17, .17)
            radius = scene.random.uniform(.8, 1.3) * size
            tx, ty = x + radius * math.cos(angle), y + radius * math.sin(angle)
            tz = z + (3.19 + scene.random.uniform(-.29, .48)) * size
            trunks.beam((x, y, tz - .84), (tx, ty, tz), .12, .084)
            crown = [(radius * math.cos(i * math.tau / 7), radius * math.sin(i * math.tau / 7)) for i in range(7)]
            branches.loft([[(tx + a * scale, ty + b * scale, tz + elevation * size) for a, b in crown]
                           for scale, elevation in ((.22, 0), (1, .38), (.81, .91), (.21, 1.25))])
    stone = scene.batch("EntranceInscriptionStone", "granite")
    outline = [(-1.74, -.40), (-.61, -.54), (.72, -.36), (1.5, -.13), (1.37, .74), (.21, 1.12), (-1.19, .77)]
    stone.loft([[(x * scale - 4.8 + shift, y * scale - 4.9, z) for x, y in outline]
                for scale, shift, z in ((.94, .13, -.18), (1.26, -.08, .94), (.93, -.29, 2.97), (.41, -.41, 3.85))])
    inscription(scene, stone)


def inscription(scene, stone):
    # 沿题石正面逐笔投影。笔画盖住石面，厚度深入网格以免留下浮空边。
    strokes = {
        "百": (((0, .98), (1, .98)), ((.50, .95), (.39, .74)),
              ((.20, .73), (.20, .08), (.85, .08), (.85, .73), (.20, .73)), ((.20, .42), (.85, .42))),
        "药": (((.05, .83), (.97, .83)), ((.35, .99), (.34, .72)), ((.68, .98), (.67, .71)),
              ((.26, .68), (.08, .45), (.31, .47)), ((.40, .55), (.11, .24), (.37, .30)),
              ((.06, .09), (.39, .15)), ((.64, .70), (.47, .43)),
              ((.58, .58), (.96, .58), (.90, .13), (.80, .05), (.69, .12)), ((.65, .43), (.75, .31))),
        "园": (((.04, .94), (.04, .06), (.97, .06), (.97, .94), (.04, .94)),
              ((.29, .72), (.72, .72)), ((.22, .54), (.80, .54)),
              ((.43, .54), (.39, .35), (.24, .20)), ((.62, .52), (.61, .23), (.80, .23), (.84, .32))),
    }
    carving = scene.batch("InscriptionGlyphs", "ink", solid=False)
    surface = BVHTree.FromPolygons(stone.vertices, stone.faces)

    def project(x, z):
        point, _, _, _ = surface.ray_cast(Vector((x, -12, z)), Vector((0, 1, 0)), 14)
        if point is None:
            raise ValueError(f"题石笔画超出表面：{x}, {z}")
        return point

    for row, character in enumerate("百药园"):
        for stroke in strokes[character]:
            for (a, b), (c, d) in zip(stroke[:-1], stroke[1:], strict=True):
                x1, x2 = -5.58 + .66 * a, -5.58 + .66 * c
                z1, z2 = 2.65 - row * .73 + .54 * b, 2.65 - row * .73 + .54 * d
                length = math.hypot(x2 - x1, z2 - z1)
                nx, nz = (z1 - z2) / length * .028, (x2 - x1) / length * .028
                steps = math.ceil(length / .075)
                for i in range(steps):
                    s, t = i / steps, (i + 1) / steps
                    x_a, z_a = x1 + s * (x2 - x1), z1 + s * (z2 - z1)
                    x_b, z_b = x1 + t * (x2 - x1), z1 + t * (z2 - z1)
                    first = project(x_a + nx, z_a + nz)
                    second = project(x_b + nx, z_b + nz)
                    third = project(x_b - nx, z_b - nz)
                    fourth = project(x_a - nx, z_a - nz)
                    # 同一笔画的分段面独立封闭，端面错开一点防止重导入时交接顶点被合并。
                    tiny = Vector(((x2 - x1) / length, 0, (z2 - z1) / length)) * .00015
                    points = (first + tiny, second - tiny, third - tiny, fourth + tiny)
                    vertices = [tuple(point + Vector((0, offset, 0))) for offset in (-.009, .024) for point in points]
                    carving.add(vertices, ((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4),
                                           (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)))


def yellow_maple(scene):
    road(scene)
    platform = scene.batch("CliffTerrace", "wall")
    inlays = scene.batch("OctagonalFloorInlay", "gold", solid=False)
    blue = scene.batch("OuterInlay", "inlay", solid=False)
    paving = scene.batch("TerracePaving", "pavers", solid=False)
    platform.box((0, 10.5, .69), (19.36, 20.75, 1.82))
    for i in range(-7, 8):
        for j in range(11):
            x, y = i * 1.245, 1.02 + j * 1.237
            paving.box((x, y, 1.59), (1.211, 1.204, .042))
    for index in range(8):
        stage = .2 + index * .195
        platform.box((0, -7.7 + index, stage / 2 - .39), (5.45, 1.10, stage + .81))
    for radius in (2.85, 4.28):
        ends = [(radius * math.cos(i * math.tau / 8 + .39), 7 + radius * math.sin(i * math.tau / 8 + .39), 1.607) for i in range(8)]
        for a, b in zip(ends, ends[1:] + ends[:1], strict=True):
            inlays.beam(a, b, .17, .063)
    for radius, depth, material in ((4.56, .21, blue), (1.44, .075, inlays), (1.22, .039, inlays)):
        points = [(radius * math.cos(i * math.tau / 16 + .39), 7 + radius * math.sin(i * math.tau / 16 + .39), 1.619) for i in range(16)]
        if radius > 4:
            points = points[::2]
        for a, b in zip(points, points[1:] + points[:1], strict=True):
            material.beam(a, b, depth, .047)
    guard = scene.batch("TerraceParapet", "wall")
    hall(scene, 0, 16.65, 1.64, 14, 5.20, 3)
    for x in (-7, 7):
        hall(scene, x, 17.30, 1.62, 4.19, 4.29, 1, enclosure=False)
        for y in (3.3, 8.12, 12.9):
            guard.box((x * 1.27, y, 1.96), (.38, .45, .68))
            guard.box((x * 1.27, y, 2.43), (.47, .5, .20))
            guard.box((x * 1.27, y, 2.61), (.36, .39, .13))
            lantern(scene, x * 1.27, y, 2.68)
    rocks(scene, [(-11.1, 20.5, 2.6, 5.91), (-3.87, 24, 3.5, 7.9), (5.17, 24, 3.4, 8.54),
                  (12.87, 22, 2.6, 5.57), (17.27, 19, 2.74, 6.81), (-22, 17, 2.07, 4.5),
                  (-20, 0, 2.28, 3.66), (23, -.2, 1.39, 5.75),
                  (-22, -15.5, 3.4, 5.4), (-15, -22, 2.79, 4.12), (-8.8, -26, 2.48, 3.12),
                  (7.9, -25, 2.3, 3.63), (14.3, -20, 2.65, 5.20), (22.4, -16.1, 3.59, 6.1)])


def jagged_pillar(scene, mesh, x, y, width, height, *, ground=None, lean=0):
    z = scene.level(x, y) - .18 if ground is None else ground
    phase = scene.random.uniform(-math.pi, math.pi)
    ribs = [scene.random.uniform(.79, 1.21) for _ in range(7)]
    points = [(ribs[i] * math.cos(i * math.tau / 7 + phase),
               ribs[i] * math.sin(i * math.tau / 7 + phase)) for i in range(7)]
    mesh.loft([[(x + shift * lean + a * width * scale, y + b * width * scale, z + height * level)
                for a, b in points]
               for scale, shift, level in ((1, 0, 0), (1.08, .21, .28), (.75, .50, .66), (.16, 1, 1))])


def stone_scatter(scene, center, spread, count, label):
    scatter = scene.batch(label, "basalt", solid=False)
    for index in range(count):
        x = center[0] + scene.random.uniform(-spread[0], spread[0])
        y = center[1] + scene.random.uniform(-spread[1], spread[1])
        size = scene.random.uniform(.09, .54)
        depth = scene.random.uniform(.08, .19)
        z = scene.level(x, y)
        scatter.box((x, y, z + .15 * depth), (size * 1.31, size, depth), index * .631)


def annulus(mesh, center, radius, width, depth, sides=40):
    cx, cy, z = center
    angles = [index * math.tau / sides for index in range(sides)]
    vertices = [(cx + dist * math.cos(angle), cy + dist * math.sin(angle), z + height)
                for angle in angles for dist, height in
                ((radius - width / 2, -depth / 2), (radius + width / 2, -depth / 2),
                 (radius + width / 2, depth / 2), (radius - width / 2, depth / 2))]
    faces = [(i * 4 + corner, i * 4 + (corner + 1) % 4, ((i + 1) % sides) * 4 + (corner + 1) % 4,
              ((i + 1) % sides) * 4 + corner) for i in range(sides) for corner in range(4)]
    mesh.add(vertices, faces)


def ruin_column(scene, x, y, height):
    stone = scene.batch("RuinedCourtMasonry", "wall")
    shafts = scene.batch("RuinedCourtColumns", "basalt")
    base = scene.level(x, y)
    stone.box((x, y, base + .11), (1.68, 1.79, .48))
    stone.box((x, y, base + .44), (1.32, 1.35, .21), .02)
    shafts.cylinder((x, y, base + .50), .432, height, 8, math.pi / 8)
    if height > 2.25:
        stone.box((x, y, base + .49 + height), (1.19, 1.21, .25), -.07)


def ice_fire_trial(scene):
    road(scene, length=27)
    ground = scene.batch("TrialFlagstones", "pavers", solid=False)
    for x in range(-12, 13, 2):
        for y in range(-7, 12, 2):
            if scene.random.random() < .14:
                continue
            z = scene.level(x, y) - .025
            ground.box((x + scene.random.uniform(-.17, .17), y, z),
                       (1.76, 1.8, .095), scene.random.uniform(-.075, .075))
    for x, y, height in ((-10, -2, 1.28), (-10, 4, 3.6), (-10, 9, 2.84), (11, -2, .96),
                         (9.5, 3.5, 3.75), (11.9, 8.2, .71), (3.3, 10.5, 2.17), (-2, 8, .56)):
        ruin_column(scene, x, y, height)
    stone_scatter(scene, (-10, 4), (10, 14), 91, "UnseatedCourtRubble")
    stone_scatter(scene, (11, 5), (10, 13), 92, "UnseatedCourtRubble")
    cliff = scene.batch("SplitChasmWalls", "basalt")
    ice = scene.batch("IceGateCrystals", "frost", solid=False)
    cold = scene.batch("IceGateScreen", "coldlight", solid=False)
    fire = scene.batch("FireGateStreams", "lava", solid=False)
    bright = scene.batch("FireGateVeins", "ember", solid=False)
    for x in (-23, -17, -4.2, 1.1, 5.6, 18.3, 24.2):
        jagged_pillar(scene, cliff, x, 23.7 + scene.random.uniform(-2.7, 2.4),
                      scene.random.uniform(2.3, 3.6), scene.random.uniform(8.1, 13.4),
                      lean=scene.random.uniform(-.81, .92))
    for flank in (-1, 1):
        for index in range(9):
            x = flank * (15.3 + .94 * index)
            y = -6.3 + 3.43 * index
            jagged_pillar(scene, cliff, x, y, scene.random.uniform(.9, 2.0), scene.random.uniform(2.4, 8.3),
                          lean=scene.random.uniform(-.45, 1.5))
    for index in range(15):
        x = -10.9 + .48 * (index - 7)
        y = 22.1 + .28 * math.cos(index * 1.2)
        height = 7.79 - .064 * (index - 7) ** 2
        ice.box((x, y, height / 2), (.42, .48 + index % 3 * .12, height), .08 + index % 4 * .042)
        for level in (2.1, 3.8, 5.5):
            cold.beam((x - .20, y - .45, level - .02), (x + .18, y - .43, level + .04), .026, .029)
    for x, y in ((-15.6, 15.5), (-14.3, 14.0), (-6.3, 15.1), (-7.5, 13.2), (-16, 18.5), (-4.2, 16.9)):
        jagged_pillar(scene, ice, x, y, .32, scene.random.uniform(.8, 2.31), lean=.36)
    hot_x = 12.1
    for index in range(13):
        x = hot_x + (index - 6) * .47
        y = 22.8 + .42 * math.cos(index * .66)
        elevation = scene.random.uniform(3.75, 8.85)
        fire.beam((x, y, .07), (x + .51 * math.sin(index), y + .78, elevation), .28, .34)
        bright.beam((x + .024, y - .15, 1.7), (x + .42 * math.sin(index), y + .41, elevation * .83), .072, .115)
    for side in (-1, 1):
        for index in range(11):
            start_y = 8.9 + 1.23 * index
            x = hot_x + side * (3.4 + .43 * math.sin(index * .61))
            z = scene.level(x, start_y) + .12
            fire.box((x, start_y, z), (.47, 1.305, .13), -.07 + .13 * math.sin(index))


def spirit_abyss(scene):
    waste = scene.batch("AbyssRoadFragments", "pavers", solid=False)
    for index in range(31):
        y = -26 + index * 1.45
        for column in (-1, 0, 1):
            if scene.random.random() < .18:
                continue
            x = column * 1.04 + scene.random.uniform(-.26, .26)
            waste.box((x, y, -.02), (scene.random.uniform(.79, 1.05), 1.27, .12), scene.random.uniform(-.24, .21))
    peaks = scene.batch("MistRidgePeaks", "scoria")
    stone_scatter(scene, (0, 2), (17, 22), 105, "BrokenPavingShards")
    for x, y, height, lean in ((-25, 15, 11, 2.7), (22, 21, 14, -1.8), (-13, 26, 16, 2.2), (10, 26, 19, -.8),
                               (-18, 18, 10, -1.6), (16, 15, 8, 2.4), (25, 12, 8, -1.1)):
        jagged_pillar(scene, peaks, x, y, 2.20, height, lean=lean)
    shards = scene.batch("SlantedShards", "basalt")
    trunks = scene.batch("TwistedDeadwood", "charcoal")
    for flank in (-1, 1):
        for index in range(9):
            x = flank * (4.3 + scene.random.uniform(0, 14))
            y = -19 + index * 4.63
            jagged_pillar(scene, shards, x, y, scene.random.uniform(.27, .56), scene.random.uniform(.83, 3.48),
                          lean=flank * scene.random.uniform(.51, 1.86))
            if index % 2:
                continue
            base = Vector((x, y, scene.level(x, y) - .08))
            middle = base + Vector((.48 * flank, -.34, scene.random.uniform(1.7, 2.4)))
            tip = middle + Vector((-.82 * flank, .84, scene.random.uniform(2.2, 4.3)))
            trunks.beam(base, middle, .39, .38)
            trunks.beam(middle, tip, .30, .29)
            for direction in (-1, 1):
                fork = tip + Vector((direction * 2.11, -.41 * direction, 1.01))
                branch = fork + Vector((direction * 1.04, .44, .27))
                trunks.beam(middle.lerp(tip, .67), fork, .15, .14)
                trunks.beam(fork, branch, .081, .075)


def luoyun_cave(scene):
    expanded = scene.layout.id == "luoyun-breakthrough"
    if not expanded:
        road(scene, length=24)
    center = (0, 10.4)
    paving = scene.batch("MeditationDais", "stage")
    carvings = scene.batch("DaisIncisions", "carving", solid=False)
    pool = scene.batch("CavePool", "water", solid=False)
    curb = scene.batch("PoolBasinRim", "basalt")
    pool.cylinder((*center, -.38), 10.4, .061, 64)
    if expanded:
        for index in range(1, 52):
            angle = -math.pi / 2 + index * math.tau / 52
            if abs(math.cos(angle) * 10.46) < 1.50 and math.sin(angle) < 0:
                continue
            curb.box((center[0] + 10.46 * math.cos(angle), center[1] + 10.46 * math.sin(angle), -.02),
                     (1.31, .38, .36), angle + math.pi / 2)
    else:
        annulus(curb, (*center, -.19), 10.46, .38, .40, 52)
    paving.cylinder((*center, -.55), 4.78, .97, 64)
    paving.cylinder((*center, .415), 4.66, .057, 64, .017)
    for radius, width in ((4.38, .067), (4.14, .052), (3.42, .080), (3.31, .042)):
        annulus(carvings, (*center, .475), radius, width, .038, 64)
    for i in range(32):
        angle = i * math.tau / 32
        a = (3.64 * math.cos(angle - .052), center[1] + 3.64 * math.sin(angle - .052), .477)
        b = (3.92 * math.cos(angle), center[1] + 3.92 * math.sin(angle), .477)
        c = (3.64 * math.cos(angle + .052), center[1] + 3.64 * math.sin(angle + .052), .477)
        carvings.beam(a, b, .052, .041)
        carvings.beam(b, c, .050, .042)
    access = scene.batch("CaveAccessSteppingStones", "stage")
    for index in range(12):
        y = -.72 + .56 * index
        h = (.085 + .035 * index) if expanded else (.05 + .031 * index)
        access.box((0, y, (h - .78) / 2), (2.18, .587, h + .78))
    rockwall = scene.batch("CaveChamberRock", "basalt")
    outcrops = [(-15, -1, 2.30, 3.81), (14, -.4, 2.19, 3.94), (-11, 8, 1.46, 5.55),
                (11.7, 11, 1.73, 5.31), (-16, 16, 2.30, 5.51), (16, 16.9, 2.32, 5.81)]
    if expanded:
        for x, y, width, height in outcrops:
            jagged_pillar(scene, rockwall, x, y, width, height, lean=.65 * math.sin(x))
    else:
        rocks(scene, outcrops)
    for i in range(13):
        x = -24 + 4.04 * i
        y = 24.4 + 1.87 * math.cos(i * .91)
        jagged_pillar(scene, rockwall, x, y, scene.random.uniform(2.44, 3.38),
                      scene.random.uniform(6.34, 13.5), lean=scene.random.uniform(-.92, 1.5))
    for x, y, height in ((-7.6, 8.47, 6.23), (7.9, 14.42, 7.66)) if not expanded else ():
        flow = scene.batch("CurtainWaterfalls", "frost", solid=False)
        for i in range(9):
            offset = .128 * (i - 4)
            flow.beam((x + offset, y - .40, -.29), (x + offset + .04, y + .22, height + .20 * math.sin(i)), .093, .094)
    stone_lanterns = scene.batch("StoneLamps", "stage")
    for x, y in ((-5.8, 17.4), (8.7, 5.9), (5.3, 18.7), (-8.5, 4.4)):
        z = scene.level(x, y)
        stone_lanterns.cylinder((x, y, z -.088), .48, .24, 8, .18)
        stone_lanterns.cylinder((x, y, z+.13), .22, .65, 8, .18)
        stone_lanterns.cylinder((x, y, z+1.11), .34, .14, 6, .19)
        lantern(scene, x, y, z+.77)
    reeds = scene.batch("CaveFluorescentReeds", "lightstream", solid=False)
    for i in range(39):
        angle = scene.random.uniform(0, math.tau)
        radius = scene.random.uniform(11.3, 13.2)
        x, y = radius * math.cos(angle), center[1] + radius * math.sin(angle)
        z = scene.level(x, y)
        reeds.beam((x, y, z), (x + .13, y - .052, z + scene.random.uniform(.34, .77)), .047, .049)
    if expanded:
        return
    rays = scene.batch("SeparateSkyOmen", "lightstream", solid=False)
    plume = (19.2, 18.7, 8.6)
    rays.beam((plume[0], plume[1], 1.0), (plume[0] + .19, plume[1]-.21, 17.42), .19, .22)
    for i in range(8):
        angle = i * math.tau / 8
        fork = (plume[0] + 2.2 * math.cos(angle), plume[1] + 2.2 * math.sin(angle), 11.2 + .42 * (i % 3))
        end = (plume[0] + 5.9 * math.cos(angle + .20), plume[1] + 5.9 * math.sin(angle + .20), 12.4 + .62 * (i % 4))
        rays.beam(plume, fork, .090, .069)
        rays.beam(fork, end, .039, .040)


def luoyun_garden(scene):
    path = scene.batch("LuoyunGardenPath", "pavers")
    path.loft([[(x - 1.36, y, z - .21), (x - 1.36, y, z), (x + 1.36, y, z), (x + 1.36, y, z - .21)]
               for x, y, z in scene.layout.route[:5]])
    plots = scene.batch("LuoyunGardenBeds", "herbsoil")
    plants = scene.batch("LuoyunMedicinalRows", "luoyun-forage", solid=False)
    moss = scene.batch("LuoyunVegetatedLedges", "luoyun-moss", solid=False)
    paving = scene.batch("LuoyunWetPathFlags", "riverstone", solid=False)
    for index in range(33):
        y = -27.5 + index * .79
        paving.box((.12 * math.sin(index), y, .043), (2.42 - .25 * math.sin(index * 2), .71, .099),
                   .048 * math.cos(index))
    for side in (-1, 1):
        for row in range(6):
            x = side * (2.35 + row * .9)
            for span in (-21.9, -15.5):
                plots.box((x, span, scene.level(x, span) + .13), (.53, 5.18, .27), .012 * side)
                for index in range(17):
                    y = span - 2.37 + index * .29
                    base = scene.level(x, span) + .265
                    phase = scene.random.uniform(-.2, .2)
                    for direction in (-1, 1):
                        fork = (x + direction * (.13 + .045 * math.sin(index)), y + phase, base + .19 + .07 * row / 6)
                        plants.beam((x, y, base - .015), fork, .075, .039)
        for index in range(16):
            y = -25 + 1.45 * index
            x = side * (7.6 + 1.7 * math.sin(index * .61))
            z = scene.level(x, y)
            violet_flowers(scene, (x, y), .49, 6, ground=z)
            moss.cylinder((x, y, z - .027), .70, .13, 7, index * .35)

    x, y = -11.0, -19.8
    base = scene.level(x, y)
    cabin = scene.batch("LuoyunHerbHouse", "wood")
    thatch = scene.batch("LuoyunHerbHouseThatch", "luoyun-thatch")
    timber = scene.batch("LuoyunHerbHouseBraces", "fallen-bark", solid=False)
    cabin.box((x, y, base + .43), (6.8, 5.05, .77), .015)
    cabin.box((x, y + .46, base + 1.59), (6.25, 3.48, 2.17), .015)
    for offset in (-2.85, -1.13, 1.14, 2.85):
        cabin.box((x + offset, y - 2.13, base + 1.66), (.18, .20, 2.38))
        timber.beam((x + offset, y - 2.13, base + 2.20), (x + offset * .87, y - 2.13, base + 2.54), .09, .105)
    for index in range(5):
        top = base + (index + 1) * .16
        cabin.box((x, y - 4.25 + .42 * index, (base + top) / 2), (2.34, .45, top - base))
    thatch.roof((x, y, base + 2.82), 7.4, 5.9, 1.21)
    for side in (-1, 1):
        for strip in range(25):
            px = x + 6.63 * (strip / 24 - .50)
            timber.beam((px, y + side * 2.70, base + 3.17), (px, y + side * .35, base + 3.80),
                        .037 + .025 * math.sin(strip) ** 2, .049)


def luoyun_rock_chamber(scene):
    rock = scene.batch("LuoyunRoof", "luoyun-wet-rock")
    sections = []
    for index in range(23):
        y = -1.0 + index * 1.39
        span = 11.5 + 2.70 * math.sin(index * math.pi / 22) + .53 * math.sin(index * .63)
        height = 5.35 + 4.30 * math.sin(index * math.pi / 30)
        profile = []
        for j in range(23):
            angle = j * math.pi / 22
            x = span * math.cos(angle) + .39 * math.sin(index * .84 + j * .79)
            z = -.73 + height * math.sin(angle) ** .67 + .40 * math.sin(index * .61 + j * .91)
            profile.append((x, y + .32 * math.cos(index * .81 + j * .37), z))
        shell = [(x * 1.14, y, z + 2.15 + .34 * math.cos(j * .69 + index * .44))
                 for j, (x, y, z) in enumerate(profile)]
        sections.append(profile + shell[::-1])
    rock.loft(sections)

    formations = scene.batch("LuoyunStalactites", "luoyun-wet-rock")
    fern = scene.batch("LuoyunCaveEdgeFerns", "luoyun-moss", solid=False)
    back = scene.batch("LuoyunChamberRearWall", "luoyun-wet-rock")
    for index in range(6):
        x = -12.9 + index * 5.1
        y = 27.3 + .66 * math.cos(index * 2.2)
        z = -.28 + .16 * math.sin(index)
        back.box((x, y, z + 4.8), (6.5, 3.2, 10.2 + .77 * math.sin(index * 2.7)),
                 .12 * math.cos(index * 1.13), .062 * math.sin(index * 1.64))
    for index in range(47):
        x = scene.random.uniform(-11, 11)
        y = scene.random.uniform(.3, 26)
        angle = math.acos(max(-1, min(1, x / 13)))
        top = (5.25 + 4.13 * math.sin((y + 1) * math.pi / 41)) * math.sin(angle) ** .67 - .58
        span = scene.random.uniform(.12, .65)
        depth = scene.random.uniform(.67, 2.26)
        if abs(x) < 2.1 and y < 4.2:
            depth *= .50
        ring = [(math.cos(j * math.tau / 7), math.sin(j * math.tau / 7)) for j in range(7)]
        formations.loft([[(x + a * span * radius, y + b * span * radius, top - d * depth) for a, b in ring]
                         for radius, d in ((.075, 1), (.37, .48), (1, -.36))])
    for center in ((-9.8, 5.1), (-11.1, 13.2), (10.4, 7.5), (8.4, 17.2), (-7.5, 21.2), (4.7, 21.5)):
        for index in range(12):
            x = center[0] + .52 * math.sin(index * 3.36)
            y = center[1] + .63 * math.cos(index * 2.8)
            z = scene.level(x, y)
            for side in (-1, 1):
                fern.beam((x, y, z + .04), (x + side * .35, y + .39, z + .45 + .28 * math.cos(index)), .081, .055)

    ridges = scene.batch("LuoyunPeakSilhouettes", "luoyun-wet-rock")
    leaves = scene.batch("LuoyunRidgeVegetation", "luoyun-moss", solid=False)
    peaks = ((-24, 17, 4.7, 19.8), (22, 16, 5.3, 22.6), (-20.1, 25.7, 4.03, 23.92),
             (18.9, 27.2, 3.4, 18.48), (10.2, 27.4, 3.1, 16.05), (-4.7, 27.5, 3.17, 15.6),
             (-18.1, 2.5, 3.6, 14.7), (20.5, 2.1, 3.14, 13.3))
    for index, (x, y, width, height) in enumerate(peaks):
        jagged_pillar(scene, ridges, x, y, width, height, lean=1.7 * math.sin(index * 2))
        for part in range(15):
            angle = part * .77
            level = .44 + .50 * (part / 14)
            spread = max(.25, 1.2 - level)
            p = (x + width * spread * math.cos(angle), y + width * spread * math.sin(angle), height * level)
            leaves.cylinder(p, .6 + .49 * math.sin(part + index) ** 2, .52, 8, .15)


LUOYUN_MARKERS = {"Breakthrough_Dais": (0, 10.4, .472), "Breakthrough_Soul": (0, 9.19, .64),
                 "Breakthrough_SkyOrigin": (0, 10.4, 11.6)}


def luoyun_breakthrough(scene):
    luoyun_garden(scene)
    luoyun_cave(scene)
    luoyun_rock_chamber(scene)
    for name, position in LUOYUN_MARKERS.items():
        anchor = bpy.data.objects.new(name, None)
        anchor.location = position
        bpy.context.collection.objects.link(anchor)


def huanglong_formation(scene):
    platforms = scene.batch("FormationPillars", "basalt")
    rune = scene.batch("GoldenFormationCircles", "formation", solid=False)
    fire = scene.batch("FormationFireLanes", "ember", solid=False)
    for index, (x, y) in enumerate(((-10, 1.3), (10.5, 2.7), (-6.8, 10.1), (7.1, 10.9), (-11.6, 17.6), (12.6, 17.9))):
        z = scene.level(x, y)
        platforms.cylinder((x, y, z-.23), 1.62, .39, 12, index * .081)
        platforms.cylinder((x, y, z+.12), .36, 1.65, 8)
        for radius in (.87, 1.31, 1.48):
            annulus(rune, (x, y, z+.19), radius, .064, .036, 32)
        for direction in range(8):
            a = direction * math.tau / 8
            rune.beam((x + .89 * math.cos(a), y + .89 * math.sin(a), z+.203),
                      (x + 1.39 * math.cos(a+.13), y + 1.39 * math.sin(a+.13), z+.204), .086, .041)
        rune.cylinder((x, y, z + 1.64), .30, .30, 9)
    for flank in (-1, 1):
        for i in range(19):
            y = -.41 + i * 1.19
            x = flank * (16.0 + .119 * i + .88 * math.sin(i * .34))
            z = scene.level(x, y)
            fire.box((x, y, z + .14), (scene.random.uniform(.31, .68), 1.28, .28), .14 * math.sin(i*.3))
            if i % 3 == 0:
                fire.beam((x - .09, y, z + .09), (x + .23, y + .31, z + 1.44), .107, .085)
    for x, y, height in ((-24, 9, 7.3), (-19, 20, 12.1), (18, 19, 9.2), (25, 7, 7.7), (-12, 27, 10.1), (12, 26, 11.6)):
        jagged_pillar(scene, platforms, x, y, 2.64, height, lean=.84)
    stone_scatter(scene, (0, 9), (17, 19), 78, "FormationGroundScraps")


def arched_wall(mesh, x, y, middle, width, rise, depth, thickness):
    rings = []
    for index in range(19):
        angle = math.pi * index / 18
        dx, dz = math.cos(angle), math.sin(angle)
        east = x + dx * width / 2
        west = x + dx * (width / 2 + thickness)
        lower = middle + dz * rise
        upper = middle + dz * (rise + thickness)
        rings.append([(east, y - depth / 2, lower), (west, y - depth / 2, upper),
                      (west, y + depth / 2, upper), (east, y + depth / 2, lower)])
    mesh.loft(rings)


def sailing_boat(scene, x, y, scale):
    hull = scene.batch("WoodenBoatHulls", "red", solid=False)
    masts = scene.batch("BoatMasts", "wood", solid=False)
    sail = scene.batch("ClothSails", "plaster", solid=False)
    profile = ((0, -2.6), (.74, -1.66), (.88, .70), (.57, 2.0), (0, 2.73),
               (-.57, 2.0), (-.88, .70), (-.74, -1.66))
    hull.loft([[(x + a * scale * width, y + b * scale * reach, z) for a, b in profile]
               for width, reach, z in ((.67, .78, -.65), (1, 1, -.19))])
    masts.cylinder((x, y+.11, -.23), .055 * scale, 3.54 * scale, 8)
    rings = []
    for level in range(7):
        vertical = (-.01 + .42 * level) * scale
        broad = (1.42 - .13 * level - .03 * math.sin(level)) * scale
        shift = .12 * math.sin(level * .24)
        rings.append([(x + shift, y - broad, vertical), (x + shift + .14, y - broad * .49, vertical),
                      (x + shift + .16, y + .12, vertical), (x + shift + .108, y + .12, vertical),
                      (x + shift + .088, y - broad * .49, vertical), (x + shift -.052, y - broad, vertical)])
        if level:
            masts.beam((x + shift + .1, y + .12, vertical), (x + shift + .01, y - broad, vertical), .037, .037)
    sail.loft(rings)
    masts.beam((x, y + .12, 3.19 * scale), (x, y - 2.1 * scale, -.19), .032, .034)


def waterfront(scene):
    sea_surface = scene.batch("HarborWater", "water", solid=False)
    for flank in (-1, 1):
        sea_surface.box((flank * 16.49, -8.1, -.66), (26.5, 34.3, .099))
    quay = scene.batch("HarborStoneQuay", "limestone")
    boards = scene.batch("PierPlanks", "wood")
    piles = scene.batch("PierPiles", "wood")
    quay.box((0, 6.72, -.14), (55.6, 4.1, .61))
    for x in (-19.08, -11.48, 11.8, 20.7):
        quay.box((x, .76, -.30), (3.43, 9.2, .69))
        for index in range(11):
            y = -4.0 - .64 * index
            boards.box((x, y, -.05), (2.94, .611, .27))
            if index % 3 == 0:
                for dx in (-1.22, 1.22):
                    piles.cylinder((x + dx, y + .109, -.74), .132, 1.12, 8)
    # 中轴为自由补景步行路线，两侧才保留连续可见的湾水。
    road(scene, length=30)
    for x, y, s in ((-22.8, -12.3, .97), (-15, -2.7, .83), (15.93, -8.8, .91),
                     (24.1, -13.7, 1.19), (-7.5, -13.8, .88), (7.4, -3.9, .95)):
        sailing_boat(scene, x, y, s)


def coastal_mountain_port(scene):
    waterfront(scene)
    rock = scene.batch("PortMountain", "basalt")
    blocks = scene.batch("TerracedHillBases", "limestone")
    for x, y, radius, height, lean in ((-25, 22, 4.2, 11.9, -.85), (-14, 25, 5.7, 15.1, 1.11),
                                        (-6.0, 23.0, 6.0, 16.5, -1.1), (14, 24, 5.2, 12.9, 1.4),
                                        (25, 23, 3.2, 14.2, -.9)):
        jagged_pillar(scene, rock, x, y, radius, height, lean=lean)
    levels = ((13.0, 2.62, 12.7), (17.25, 5.93, 9.65), (21.5, 9.43, 6.38))
    arcade = scene.batch("TierArcadeVaults", "limestone")
    for y, z, edge in levels:
        blocks.box((0, y + 1.93, z / 2 - .39), (edge * 2.3, 4.48, z + .81))
        for x in range(-int(edge), int(edge)+1, 4):
            arched_wall(arcade, x, y - .65, z - 1.62, 2.55, 1.15, 1.1, .26)
            for dx in (-1.45, 1.45):
                blocks.box((x + dx, y - .65, z - 2.28), (.39, 1.12, 1.35))
    for x, y, z, width in ((-20, 10.36, .28, 4.34), (-14.4, 9.6, .37, 4.52), (15.2, 9.57, .43, 3.87),
                            (21.4, 10.74, .64, 4.37), (-7.6, 14, 2.62, 4.71), (7.65, 14.12, 2.62, 4.25),
                            (-5.05, 18.1, 5.93, 4.1), (4.87, 18.08, 5.93, 4.06), (0, 22.01, 9.43, 8.43)):
        hall(scene, x, y, z, width, 3.8 if z < 8 else 5.0, 2)
    for x, y in ((-23, 14.3), (-19, 18.4), (18.8, 16.1), (21.5, 20.5)):
        scene.instance("Pine", x, y, .43, .52, solid=False)
    lamp_posts = scene.batch("QuaysideLampPosts", "limestone")
    lamp_roofs = scene.batch("QuaysideLampRoofs", "roof", solid=False)
    for side in (-1, 1):
        for index in range(10):
            x = side * (4.36 + 2.25 * index)
            y = 5.31
            lamp_posts.cylinder((x, y, .17), .29, .43, 8, .16)
            lamp_posts.cylinder((x, y, .59), .13, 2.07, 9, .19)
            lamp_posts.cylinder((x, y, 2.65), .24, .31, 8, .16)
            lantern(scene, x, y, 2.94)
            lamp_roofs.roof((x, y, 3.35), .82, .81, .27)


def celestial_watergate(scene):
    waterfront(scene)
    stone = scene.batch("WaterGateWalls", "limestone")
    cliff = scene.batch("CelestialCliffs", "basalt")
    for x, y, radius, height in ((-25, 24.2, 4.1, 14.88), (-16, 25, 5.8, 18.1), (-6.6, 28.2, 4.69, 20.07),
                                  (7.8, 27.1, 4.6, 17.84), (17, 25, 5.3, 21.2), (25, 24.3, 4.23, 16.74)):
        jagged_pillar(scene, cliff, x, y, radius, height, lean=.50)
    for side in (-1, 1):
        x = side * 6.97
        stone.box((x, 17.16, 4.85), (3.15, 4.94, 11.60))
        hall(scene, x, 17.16, 10.61, 4.30, 4.69, 2)
        for j in range(3):
            branch_x = side * (11.2 + 4.97 * j)
            height = 8.3 - .93 * j
            stone.box((branch_x, 17.51, height / 2 - .24), (5.16, 3.31, height + .71))
            hall(scene, branch_x, 17.51, height, 3.92, 3.60, 1)
        for dx in (-.79, .77):
            stone.box((x + dx, 14.59, 4.78), (.26, .31, 10.95))
    arched_wall(stone, 0, 17.19, 7.37, 11.05, 3.20, 4.22, .86)
    curtain = scene.batch("WaterGateBlueCurtain", "coldlight", solid=False)
    shine = scene.batch("WaterGateLightRunes", "lightstream", solid=False)
    for i in range(23):
        x = .46 * (i - 11)
        y = 15.6 + .19 * math.cos(i * .60)
        top = 7.1 + 2.67 * math.sqrt(max(0, 1 - (x / 5.21) ** 2))
        curtain.box((x, y, (top - .65) / 2), (.44, .13 + .058 * (i % 3), top + .65))
        if i % 2:
            shine.beam((x, y - .19, .14), (x + .035, y - .10, top - .29), .018, .025)
    pavilion_z = 13.80
    stone.box((0, 25.38, 6.73), (10.62, 7.46, 14.11))
    hall(scene, 0, 25.39, pavilion_z, 6.44, 4.51, 2, enclosure=False)
    shine.beam((0, 25.42, pavilion_z + 6.09), (0, 25.42, 26.50), .34, .41)
    for x, y in ((-20.6, 21.4), (20.20, 21.1), (-16.9, 14.35), (18.8, 13.49), (-26.3, 17.37), (27.2, 12.11)):
        scene.instance("Pine", x, y, .54, .65, solid=False)
    lookout = scene.batch("UpperStoneBridge", "limestone")
    lookout.arch((8.6, 25.78, 13.36), 12.77, 2.87, .72, .77)
    for x in (3.14, 13.95):
        lookout.box((x, 25.78, 7.0), (1.17, 2.56, 13.1))
    falls = scene.batch("CliffSideCascade", "cascade", solid=False)
    for i in range(13):
        x = -26.5 + (i - 6) * .264
        y = 19.78 + .33 * math.sin(i * .81)
        top = 12.96 + .27 * math.cos(i * .68)
        falls.beam((x, y - 2.8, -.42), (x + .16 * math.sin(i), y + .61, top), .216, .079)


def packed_jar(scene, x, y, z, radius, tint="pottery"):
    jar = scene.batch("ClayVessels", tint, solid=False)
    sides = [(math.cos(i * math.tau / 12), math.sin(i * math.tau / 12)) for i in range(12)]
    jar.loft([[(x + a * radius * size, y + b * radius * size, z + radius * height) for a, b in sides]
              for size, height in ((.59, 0), (.91, .57), (1, 1.06), (.59, 1.45), (.62, 1.62))])


def market_stall(scene, x, y, z, flank, number):
    wood = scene.batch("MarketStallFrames", "wood")
    goods = scene.batch("MarketCrates", "gold", solid=False)
    canopy = scene.batch("SuspendedAwning", ("green-cloth", "wine-cloth", "cotton")[number % 3], solid=False)
    inner, outer = x - flank * 1.45, x + flank * 1.45
    for post_x in (inner, outer):
        for post_y in (y - 1.48, y + 1.48):
            top = z + 2.60 + (post_x == outer) * .45
            wood.box((post_x, post_y, (z + top) / 2), (.13, .15, top - z + .07))
    rings = []
    for step in range(11):
        t = step / 10
        px = inner + (outer - inner) * t
        level = z + 2.62 + .41 * t - .21 * math.sin(t * math.pi)
        crown = [(px, y + fraction * 1.71, level - .16 * (1 - abs(fraction))) for fraction in (-1, -.5, 0, .5, 1)]
        rings.append(crown + [(a, b, c - .036) for a, b, c in reversed(crown)])
    caps = [(i, i + 1, 8 - i, 9 - i) for i in range(4)]
    end = (len(rings) - 1) * 10
    faces = [*caps, *(tuple(end + index for index in cap) for cap in caps)]
    for first in range(0, end, 10):
        for index in range(10):
            current, following = first + index, first + (index + 1) % 10
            faces.append((current, following, following + 10, current + 10))
    canopy.add([point for ring in rings for point in ring], faces)
    counter_x = x - flank * .55
    wood.box((counter_x, y, z + .84), (.89, 2.37, .16))
    for offset in (-.93, .95):
        wood.box((counter_x, y + offset, z + .34), (.68, .10, .81))
    for i in range(5):
        packed_jar(scene, counter_x + .08 * math.sin(i), y - .66 + i * .32, z + .93,
                   .085 + .043 * (i % 3))
    for i in range(2):
        goods.box((outer - flank * .35, y - .74 + 1.24 * i, z + .23), (.60, .64, .49), .047 * i)
        if number % 3 == i:
            for dh in (-.14, .13):
                goods.box((outer - flank * .70, y - .74 + 1.24 * i, z + .23 + dh),
                          (.10, .67, .068), .043 * i)
    if number % 2 == 0:
        wood.beam((outer, y + 1.41, z + 2.52), (inner, y + 1.41, z + 2.35), .13, .18)
    lantern(scene, inner + flank * .14, y - 1.22, z + 2.11)


def market_tower(scene):
    y = 18.69
    plinth = scene.batch("TowerEntryStone", "wall")
    frame = scene.batch("TowerVermilionColumns", "auburn")
    roof = scene.batch("TowerCurvedTileRoofs", "night-tiles")
    windows = scene.batch("TowerLuminousPaperWindows", "paper-window", solid=False)
    skirt = scene.batch("TowerRails", "gold")
    plinth.box((0, 19.86, .37), (10.71, 8.44, .80))
    plinth.box((0, 15.43, .315), (5.41, .39, .53))
    plinth.box((0, 14.98, .217), (5.63, .48, .43))
    for floor in range(5):
        width = 8.65 - floor * 1.04
        depth = 6.64 - floor * .79
        z = .78 + floor * 2.25
        frame.box((0, y + depth * .44, z + 1.01), (width, .24, 2.35))
        for flank in (-1, 1):
            x = flank * width * .48
            frame.box((x, y, z + .98), (.24, depth, 2.23))
            for side in (-1, 1):
                frame.box((x, y + side * depth * .45, z + 1.11), (.31, .32, 2.50))
            for segment in range(5):
                windows.box((x + flank * .132, y + (segment - 2) * depth * .153, z + 1.28),
                            (.039, depth * .12, .76))
            lantern(scene, flank * width * .49, y - depth * .52, z + 1.75)
        if floor:
            frame.box((0, y - depth * .47, z + 1.039), (width, .24, 2.22))
            for index in range(7):
                windows.box(((index - 3) * width / 8, y - depth * .47 - .135, z + 1.17),
                           (width * .094, .035, .79))
        roof.roof((0, y, z + 2.18), width + 1.73, depth + 1.84, width * .212)
        if floor == 0:
            for side in (-1, 1):
                frame.box((side * 3.14, y - 1.07, z + 1.08), (.29, .36, 2.24))
                frame.box((side * 2.27, y + 1.15, z + .45), (1.31, 1.84, .91))
                for offset in (-.49, .42):
                    packed_jar(scene, side * 2.24, y + 1.15 + offset, z + .913, .23)
                lantern(scene, side * 3.37, y + 1.80, z + 1.65)
        else:
            skirt.box((0, y - depth * .59, z + .16), (width + .35, .13, .23))


def tainan_market(scene):
    paving = scene.batch("UnevenStoneMarketStreet", "riverstone", solid=False)
    for row in range(38):
        y = -27.2 + row * 1.08
        for col in range(7):
            x = (col - 3.0) * .93 + .65 * math.sin((y + 10) * .092)
            z = scene.level(x, y)
            slope = math.atan2(scene.level(x, y + .50) - scene.level(x, y - .50), 1.0)
            paving.box((x + scene.random.uniform(-.047, .047), y + scene.random.uniform(-.024, .024), z - .037),
                       (1.023, .87, .132), math.pi / 2 + scene.random.uniform(-.035, .035), -slope)
    for flank in (-1, 1):
        for i, y in enumerate((-15.3, -10.8, -5.8, -1.17, 3.35, 7.9)):
            x = flank * (5.8 + .34 * math.sin(i * 1.4))
            market_stall(scene, x, y, scene.level(x, y), flank, i + (flank == 1))
        for y in (-14.1, -5.3, 4.67):
            x = flank * (10.2 + .48 * math.sin(y))
            hall(scene, x, y, scene.level(x, y), 3.57, 4.04, 1)
    woods = [(x, y, .61, .82) for x, y in ((-19,-21),(-14,-15),(-18,-7),(-15,6),(-12,14),(-20,20),
             (19,-20),(16,-13),(15,-4),(17,5),(14,14),(21,21))]
    pines(scene, woods)
    rocksides(scene, [(-14,-23),(-18,-13),(-16,5),(-13,17),(14,-25),(16,-17),(16,-3),(19,12),(14,21)],
              (1.0, 2.2))
    backdrop = scene.batch("ForestEdgeRidges", "basalt")
    for x, y, h in ((-22,23,10.2),(-15.5,25.1,12.8),(-8.1,23.5,11.3),
                    (8.2,24.3,9.2),(15.3,25,11.1),(22.2,23.9,8.2)):
        jagged_pillar(scene, backdrop, x, y, 3.04, h, lean=.75)
    ropes = scene.batch("MarketOverheadLanternRopes", "charcoal", solid=False)
    posts = scene.batch("MarketLanternMasts", "wood")
    for row, y in enumerate((-11.54, -5.77, -.595, 5.77, 10.39)):
        for side in (-1, 1):
            x = side * 3.85
            z = scene.level(x, y)
            posts.box((x, y, z + 1.93), (.14, .144, 3.90))
        for index in range(8):
            start = -3.86 + index * .965
            end = start + .974
            high = 4.1 + .18 * (row > 1)
            z_start = high - .4 * math.sin(math.pi * index / 8)
            z_end = high - .4 * math.sin(math.pi * (index + 1) / 8)
            ropes.beam((start, y, z_start), (end, y, z_end), .023, .026)
            if index in (0, 2, 4, 6, 7):
                lantern(scene, start + .19, y, z_start - .63)
    market_tower(scene)
    camp = scene.batch("MarketFirepitStone", "basalt")
    coals = scene.batch("MarketFirepitEmber", "ember", solid=False)
    for x,y in ((-7.55,10.9),(7.73,10.81)):
        z = scene.level(x,y)
        annulus(camp, (x,y,z+.13), .73, .22, .36, 13)
        for i in range(7):
            a = i * math.tau / 7
            coals.beam((x + .36 * math.cos(a), y + .36 * math.sin(a), z + .11),
                       (x + .17 * math.cos(a), y + .14 * math.sin(a), z+.29+.062*i), .11, .13)


def herb_house(scene):
    y = 18.9
    floor = scene.batch("ApothecaryFloor", "wood")
    posts = scene.batch("ApothecaryFrame", "wood")
    plaster = scene.batch("ApothecaryWalls", "plaster")
    roof = scene.batch("ApothecaryEaves", "night-tiles")
    furniture = scene.batch("ApothecaryFurniture", "auburn")
    floor.box((0, 19.37, .13), (9.72, 8.63, .38))
    floor.box((0, 14.64, .07), (5.84, 1.04, .18))
    for x in (-4.47, -2.86, 2.86, 4.47):
        for offset in (-3.34, 3.59):
            posts.box((x, y + offset, 1.87), (.30, .31, 3.22))
    plaster.box((0, y + 3.98, 1.73), (9.13, .35, 2.86))
    for flank in (-1, 1):
        x = flank * 4.54
        plaster.box((x, y, 1.72), (.30, 7.83, 2.79))
        plaster.box((flank * 3.24, y - 3.50, 1.72), (2.55, .30, 2.81))
        cupboard = flank * 3.28
        furniture.box((cupboard, y + .78, 1.24), (1.23, 2.79, 1.84))
        for i in range(4):
            furniture.box((cupboard - flank * .65, y + .78, .52 + i * .48), (.15, 2.66, .11))
            for j in range(5):
                packed_jar(scene, cupboard - flank * .78, y - .14 + j * .48,
                           .58 + i * .48, .081 + .017 * (j % 3))
        lantern(scene, flank * 2.8, y - 3.42, 2.45)
    furniture.box((0, y + 2.55, 1.08), (3.11, 1.34, .19))
    for x in (-1.21, 1.21):
        furniture.box((x, y + 2.55, .65), (.15, 1.04, .83))
    for x in (-.85, -.22, .40, .98):
        packed_jar(scene, x, y + 2.5, 1.18, .14)
    gable(roof, 0, y, 3.29, 10.34, 8.63, 1.41)


def gable(mesh, x, y, z, width, depth, rise):
    x_pair = (x - width / 2, x + width / 2)
    section = [(y - depth / 2, z), (y, z + rise), (y + depth / 2, z),
               (y + depth / 2, z - .14), (y, z + rise - .14), (y - depth / 2, z - .14)]
    mesh.loft([[(edge, yy, zz) for yy, zz in section] for edge in x_pair])


def shenshou_valley(scene):
    cliffs = scene.batch("RavineSandstone", "limestone")
    for side in (-1, 1):
        for i in range(9):
            x = side * (8.6 + i*.81 + .94 * math.sin(i * .92))
            y = -20.2 + i * 4.6
            jagged_pillar(scene, cliffs, x, y, 1.9 + .33 * (i % 4),
                          5.8 + .81 * (i % 5), lean=side * .42)
    for x, y, height in ((-10.47,23.16,8.42),(-6.92,26.45,13.1),(7.14,25.15,11.5),(12.8,25.6,10.28)):
        jagged_pillar(scene, cliffs, x, y, 2.82, height, lean=.49)
    rocksides(scene, [(-10,-19),(-9,-14),(-10,-3),(-13,8),(-11,21),(9,-22),(9,-12),(11,-2),(14,7),(12,22)],
              (.9, 2.10))
    pines(scene, [(x,y,.51,.76) for x,y in ((-10,-22),(-12,-12),(-12,-4),(-13,8),(-17,12),(-12,22),
          (11,-20),(13,-11),(12,-3),(13,7),(15,14),(8,25))])
    water = scene.batch("StreamPool", "water", solid=False)
    water.cylinder((10.0, -6.1, .07), 3.11, .06, 37)
    ribbons = scene.batch("RavineWaterfall", "cascade", solid=False)
    for i in range(13):
        x = 10.0 + (i - 6) * .139
        y = -5.0 + .13 * math.sin(i * .66)
        ribbons.beam((x, y - .99, .14), (x + .20 * math.sin(i), y + .57, 7.27 - .19 * math.cos(i)), .10, .084)
    for i in range(9):
        x = -6.22 + (i - 4) * .167
        ribbons.beam((x, 24.56, .22), (x + .142, 26.83, 10.67 + .23 * math.sin(i)), .123, .069)
    stone = scene.batch("ApothecaryFootpath", "pavers", solid=False)
    for i in range(40):
        y = -27.2 + i * 1.09
        x = -1.18 * math.exp(-((y + 4.3) / 12) ** 2)
        stone.box((x, y, -.056), (1.91 - .32 * math.sin(i*.72), 1.019, .131), .08 * math.sin(i*.79))
    beds = scene.batch("HerbGardenBeds", "herbsoil")
    leaves = scene.batch("HerbGardenSeedlings", "herbs", solid=False)
    fence = scene.batch("HerbGardenFence", "wood")
    shelters = scene.batch("HerbShelterRoofs", "cotton")
    utility = scene.batch("GardenOutbuildings", "plaster")
    small_roofs = scene.batch("GardenOutbuildingRoofs", "night-tiles")
    for flank in (-1, 1):
        for i in range(3):
            x = flank * (4.5 + i * 1.8)
            y = 6.2 + .47 * i
            z = scene.level(x,y)
            beds.box((x, y, z + .17), (1.46, 6.92, .41), .007 * i)
            for j in range(11):
                for dx in (-.35, .34):
                    pos_y = y - 2.71 + j * .55 + .09 * math.sin(i + j)
                    leaves.beam((x+dx,pos_y,z+.32), (x+dx-.11,pos_y+.08,z+.66), .070, .074)
                    leaves.beam((x+dx,pos_y,z+.41), (x+dx+.18,pos_y-.09,z+.61), .097, .073)
        shelter_x = flank * 6.66
        low = scene.level(shelter_x, 10.9)
        for dx in (-2.24,2.21):
            for dy in (-1.29,1.38):
                fence.box((shelter_x+dx,10.9+dy,low+1.30),(.18,.22,2.81))
        shelters.roof((shelter_x, 10.9, low+2.79), 5.08, 3.43, .78)
        for i in range(8):
            y = .16 + i*1.74
            x = flank * 3.1
            z = scene.level(x,y)
            fence.box((x,y,z+.32),(.12,.14,.78))
            fence.box((x,y+.86,z+.58),(.115,1.61,.107))
        x, y = flank * 8.8, 16.5 + flank * 2.1
        z = scene.level(x, y)
        utility.box((x, y, z + 1.12), (2.90, 3.19, 2.48))
        gable(small_roofs, x, y, z + 2.28, 3.28, 3.64, .81)
    herb_house(scene)


def ring_ridge(scene):
    ridge = scene.batch("RingMountainRidge", "ring-shale")
    # 内趾、错层岩脊、外趾和底面构成封闭截面。南面留一段岩隘。
    section = ((-6.1, -.04), (-4.6, .12), (-3.85, .33), (-2.35, .54), (-2.75, .76),
               (-1.4, .91), (.17, 1), (.95, .86), (2.4, .61), (3.8, .45),
               (4.6, .16), (5.9, -.02), (4.4, -.064), (-4.8, -.064))
    cross_sections = []
    for i in range(113):
        phase = i / 112
        angle = -math.pi / 2 + .163 + (math.tau - .326) * phase
        radius = 19.52 + 1.32 * math.sin(angle * 3 + .45) + .92 * math.sin(angle * 6 - .37)
        peak = 6.1 + 2.9 * math.sin(angle * 2.7) ** 2 + 2.4 * math.sin(angle * 6.1 + .22) ** 4
        peak += .56 * math.sin(angle * 19.3) + .31 * math.cos(angle * 37.9)
        peak *= .63 + .37 * min(1, min(i, 112 - i) / 8)
        ring = []
        for col, (offset, level) in enumerate(section):
            fractures = .37 * math.sin(angle * 25.0 + col * .94) + .18 * math.cos(angle * 33.0 - col)
            radial = radius + offset + fractures
            x, y = radial * math.cos(angle), 1.1 + radial * math.sin(angle)
            land = scene.level(x, y) - .23
            altitude = land + peak * level + (max(level, 0) * .37 * math.sin(angle * 52 + col))
            ring.append((x, y, altitude))
        cross_sections.append(ring)
    ridge.loft(cross_sections)


def stone_strata(scene, parts):
    stone = scene.batch("SpalledRockOutcrops", "ring-shale")
    for index, (x, y, width, height) in enumerate(parts):
        ground = scene.level(x, y) - .16
        jagged_pillar(scene, stone, x, y, width, height, ground=ground, lean=.32 * math.cos(index))
        border = width * .63
        for band in range(2):
            band_height = ground + height * (.23 + band * .21)
            stone.box((x + .13 * band, y - width * .31, band_height),
                      (border * (1.88 - .35 * band), width * .72, .17 + .08 * height),
                      .20 * (index % 3), .09 * (band + 1))


def violet_flowers(scene, center, radius, count, *, ground=None):
    blossoms = scene.batch("VioletFlowerClusters", "violet-herbs", solid=False)
    leaves = scene.batch("FlowerFoliage", "wet-moss", solid=False)
    for i in range(count):
        ang = scene.random.uniform(0, math.tau)
        distance = math.sqrt(scene.random.random()) * radius
        x, y = center[0] + distance * math.cos(ang), center[1] + distance * math.sin(ang)
        z = scene.level(x, y) if ground is None else ground
        stem_h = scene.random.uniform(.095, .32)
        leaves.beam((x, y, z - .018), (x + .015, y - .065, z + stem_h), .024, .026)
        for a in (ang, ang + math.tau / 3, ang + math.tau * 2 / 3):
            dx, dy = math.cos(a), math.sin(a)
            blooms = .037 + .027 * (i % 2)
            blossoms.beam((x + .014, y - .055, z + stem_h), (x + blooms * dx, y - .06 + blooms * dy, z + stem_h + .04),
                          .038, .021 + .0022 * (i % 3))


def ravine_crossing(scene):
    bark = scene.batch("MossyLogCrossing", "fallen-bark")
    moss = scene.batch("TrunkMoss", "wet-moss", solid=False)
    start = Vector((4.48, -3.99))
    finish = Vector((8.71, 2.47))
    axis = finish - start
    perp = Vector((-axis.y, axis.x)).normalized()
    rings = []
    for i in range(25):
        t = i / 24
        middle = start.lerp(finish, t)
        half = 1.44 + .15 * math.cos(math.pi * t) + .06 * math.sin(i * .81)
        step = (t * .06 + .07) * min(1, min(i, 24 - i) / 3)
        side_profile = ((-1.0, -.23), (-.85, -.045), (-.52, 0), (-.15, .022),
                        (.31, .018), (.78, -.054), (1.0, -.18), (.69, -.51),
                        (-.13, -.66), (-.76, -.49))
        rings.append([(*tuple(middle + perp * (along * half)), level + step) for along, level in side_profile])
        if i % 2 and i < 24:
            for side in (-1, 1):
                edge = middle + perp * (side * half * .75)
                edge += axis.normalized() * scene.random.uniform(-.115, .115)
                diameter = scene.random.uniform(.18, .29)
                moss.cylinder((edge.x, edge.y, step -.11), diameter, .107, 7, i * .19)
                violet_flowers(scene, tuple(edge), .28, 10, ground=step -.04)
    bark.loft(rings)
    for t, side in ((.14, -1), (.41, 1), (.73, -1)):
        middle = start.lerp(finish, t)
        first = middle + perp * side * 1.05
        fork = middle + perp * side * 2.73 + axis.normalized() * .69
        tip = fork + perp * side * .83 + axis.normalized() * .98
        bark.beam((*tuple(first), -.22), (*tuple(fork), .032), .45, .46)
        bark.beam((*tuple(fork), .03), (*tuple(tip), -.48), .26, .25)


def bloody_forbidden_ring(scene):
    ring_ridge(scene)
    stone_strata(scene, ((-3.03, -22.63, .72, 1.64), (3.22, -21.57, .64, 1.51),
                  (-6.9, -11.1, 1.36, 2.28), (7.34, -10.12, .85, 1.42), (10.7, -5.8, 1.1, 1.95),
                  (-6.47, -4.2, 2.02, 3.81), (-7.22, 3.34, 2.19, 3.37), (-2.65, 1.70, .85, 2.31),
                  (4.0, 4.75, 1.16, 2.11), (-1.8, 6.25, 2.18, 3.93), (-5.87, 12.98, 1.26, 1.50),
                  (6.22, 14.5, .93, 1.46), (14.4, 8.2, 1.29, 1.97)))
    gravel = scene.batch("WornRavineFlagstones", "riverstone", solid=False)
    for a, b in zip(scene.layout.route[:-1], scene.layout.route[1:], strict=True):
        dx, dy = b[0] - a[0], b[1] - a[1]
        distance = math.hypot(dx, dy)
        count = math.ceil(distance / .82)
        for i in range(count):
            t = (i + .5) / count
            x, y = a[0] + dx * t, a[1] + dy * t
            if -4.1 < y < 2.5:
                continue
            for side in (-1, 1):
                shift = side * scene.random.uniform(.29, .57)
                px, py = x - dy / distance * shift, y + dx / distance * shift
                base = scene.level(px, py)
                gravel.box((px, py, base - .034), (scene.random.uniform(.48, .77), .63, .104),
                           math.atan2(dy, dx) + scene.random.uniform(-.14, .14))
    ravine_crossing(scene)
    water = scene.batch("RavineSeep", "bog", solid=False)
    water.box((-2.9, -.32, -2.0), (15.6, 1.3, .09))
    for x, y, count in ((-4.6, -16.2, 28), (3.9, -12.3, 30), (-4.8, -5.4, 30), (.8, -6.0, 25),
                        (7.85, -4.11, 36), (3.3, 1.97, 36), (9.65, 1.59, 31),
                        (7.1, 8.67, 25), (2.79, 9.31, 28), (-4.33, 8.67, 24)):
        violet_flowers(scene, (x, y), 1.2, count)
    pines(scene, [(-9.15, -15.0, .41, .62), (10.82, -14.9, .56, .68), (-9.79, -8.5, .49, .65),
                  (-8.26, 5.3, .57, .79), (13.87, 1.95, .49, .61), (-6.46, 8.11, .42, .58),
                  (-6.6, 14.9, .52, .61), (11.92, 13.2, .51, .68)])
    viewing = scene.batch("InnerRingLookout", "ring-shale")
    viewing.box((0, 12.28, -.11), (3.43, 2.96, .48), .026)
    viewing.box((-1.43, 13.91, .17), (1.08, .69, .46), -.1)
    viewing.box((1.49, 14.11, .18), (.91, .72, .56), .18)


def sacred_walkway(scene):
    route = [Vector(point) for point in scene.layout.route]
    half_width = (1.56, 1.56, 1.61, 1.47, 1.51, 1.63, 1.58, 1.51, 1.56, 1.56, 1.51, 1.64, 1.67)
    sections = []
    # 相邻坡段共用转角截面，避免脚下留缝或产生重复碰撞面。
    for i, point in enumerate(route):
        incoming = route[i] - route[max(0, i - 1)]
        outgoing = route[min(len(route) - 1, i + 1)] - route[i]
        first, second = Vector((incoming.x, incoming.y)), Vector((outgoing.x, outgoing.y))
        if not first.length:
            first = second
        if not second.length:
            second = first
        centerline = (first.normalized() + second.normalized()).normalized()
        turn = Vector((-centerline.y, centerline.x)) * half_width[i]
        end_clearance = .62 if i == len(route) - 1 else 0
        sections.append([(point.x + scale * turn.x + centerline.x * end_clearance,
                          point.y + scale * turn.y + centerline.y * end_clearance, point.z + rise)
                         for scale, rise in ((-1, -.39), (-1, 0), (1, 0), (1, -.39))])
    for label, material, start, end in (("Quay", "wood", 0, 3), ("Residential", "pavers", 3, 7),
                                        ("Bridge", "limestone", 7, 10), ("High", "pavers", 10, 12)):
        walk = scene.batch(f"Sacred{label}Walk", material)
        walk.loft(sections[start:end + 1])
    grip = scene.batch("StoneWalkSeams", "wall", solid=False)
    rails = scene.batch("CliffsAndBridgeRails", "limestone")
    trim = scene.batch("CliffRailCap", "wall", solid=False)
    wood_posts = scene.batch("SacredQuayPiles", "wood")
    for index, (a, b) in enumerate(zip(sections[:-1], sections[1:], strict=True)):
        for side in (1, 2):
            first, last = Vector(a[side]), Vector(b[side])
            length = (last - first).length
            if index < 3:
                if index < 2:
                    for fraction in (.12, .42, .76):
                        p = first.lerp(last, fraction)
                        wood_posts.cylinder(tuple(p - Vector((0, 0, 1.46))), .12, 1.62, 8, .13)
            elif index < 11:
                upper = Vector((0, 0, .84))
                lower = Vector((0, 0, .20))
                rails.beam(first + upper, last + upper, .15, .12)
                trim.beam(first + lower, last + lower, .16, .12)
                for step in range(math.floor(length / 1.55)):
                    p = first.lerp(last, (step + .49) / math.floor(length / 1.55))
                    rails.box(tuple(p + Vector((0, 0, .35))), (.19, .23, .92))
        if index in (0, 1, 4, 5, 6, 10):
            for step in range(2, 18):
                ratio = step / 19
                first = Vector(a[1]).lerp(b[1], ratio) + Vector((0, 0, .004))
                last = Vector(a[2]).lerp(b[2], ratio) + Vector((0, 0, .004))
                grip.beam(first, last, .034, .023)


def sacred_port(scene):
    # 沿用水门模块的石码头、木栈与帆船做法，重新布置在圣山游路的前段。
    water = scene.batch("SacredPortWater", "water", solid=False)
    quay = scene.batch("SacredQuayStone", "limestone")
    wood = scene.batch("SacredOuterPiers", "wood")
    crates = scene.batch("SacredHarborCargo", "wood", solid=False)
    for flank in (-1, 1):
        water.box((flank * 16.41, -17.5, -.62), (26.31, 23.50, .076))
        quay.box((flank * 13.7, -8.31, -.20), (20.4, 2.71, .73))
        for index in range(3):
            x = flank * (7.3 + 6.26 * index)
            wood.box((x, -14.1, -.015), (1.90, 9.49, .33))
            for y in (-18.45, -15.32, -11.11):
                wood.cylinder((x + .72, y, -1.36), .16, 1.72, 9, .18)
                wood.cylinder((x - .80, y + .16, -1.36), .16, 1.82, 9)
            crates.box((x + .41, -11.52, .40), (.76, .79, .49), .25 * index)
            packed_jar(scene, x - .22, -11.52, .12, .19)
    for x, y, scale in ((-10.76, -17.0, 1.1), (-17.06, -23.6, .88), (11.3, -21.03, 1.06),
                        (15.8, -16.28, .91), (24.52, -22.73, 1.19)):
        sailing_boat(scene, x, y, scale)
    for x, y, width, levels in ((-11.2, -5.1, 4.8, 2), (-6.34, -2.42, 4.33, 2), (-2.4, 3.4, 4.1, 2),
                                (-10.6, 2.75, 5.85, 2), (14.54, -9.36, 4.9, 2), (20.33, -6.26, 5.2, 2),
                                (21.4, -1.6, 3.84, 2), (25.1, -10.91, 3.73, 1)):
        hall(scene, x, y, .05, width, 3.7, levels)


def celestial_sacred_mountain(scene):
    sacred_walkway(scene)
    sacred_port(scene)
    stone = scene.batch("SacredMountainTerraces", "limestone")
    rock = scene.batch("SacredMountainEscarpment", "ring-shale")
    plants = scene.batch("CliffsideBrush", "wet-moss", solid=False)
    for x, y, width, height in ((-26, 6.91, 3.89, 17.6), (-24.8, 13.9, 3.3, 21),
                                  (-21.8, 21.6, 4.77, 25.3), (-16.7, 26.7, 3.1, 19.3),
                                  (-8.93, 27.2, 3.15, 13.8), (8, 26.43, 3.76, 18.5),
                                  (15.63, 26.71, 4.17, 21.4), (23.83, 18.32, 4.3, 18.7),
                                  (24.03, 10.25, 3.46, 16.1), (28.32, 3.6, 2.8, 11.1)):
        jagged_pillar(scene, rock, x, y, width, height, lean=scene.random.uniform(-1.13, 1.05))
        for tier in range(4):
            base = scene.level(x, y) + (.07 + tier * .16) * height
            shift = width * (1.41 - tier * .20)
            for count in range(5):
                angle = count * math.tau / 5 + tier * .48
                px, py = x + shift * math.cos(angle), y + shift * math.sin(angle)
                jagged_pillar(scene, plants, px, py, scene.random.uniform(.46, .72),
                              scene.random.uniform(.58, 1.04), ground=base, lean=.16)
    for x, y, width, elevation in ((19.64, 5.4, 5.36, 3.16), (20.0, 12.75, 5.3, 4.02),
                                   (15.7, 18.9, 4.5, 5.17), (-19.3, 22.25, 5.09, 5.35),
                                   (-23.15, 8.08, 4.0, 6.05)):
        stone.box((x, y, elevation / 2 - .16), (width, 4.57, elevation + .31))
        hall(scene, x, y, elevation, width * .98, 3.8, 2, enclosure=(y != 12.75))
    # 现有水门同样由浅色石拱、红木重檐及召示蓝光组成。
    arch = scene.batch("SacredBridgeVault", "limestone")
    arched_wall(arch, -1.2, 19.07, .85, 18.23, 4.02, 2.47, .56)
    for x in (-11.6, 9.55):
        stone.box((x, 19.05, 2.42), (2.03, 3.16, 5.21))
    standard = scene.batch("HangingBridgeStandards", "wine-cloth", solid=False)
    for x in (-7.1, -4.81, -2.47, .15, 2.7, 5.06, 7.3):
        standard.box((x, 17.27, 4.48), (.64, .065, 1.12 + .28 * math.cos(x)))
    stairs = scene.batch("SacredTowerTerrace", "limestone")
    stairs.box((-21, 7.29, 2.75), (7.1, 5.43, 6.02))
    hall(scene, -21, 7.16, 5.83, 5.73, 4.59, 2, enclosure=False)
    beam = scene.batch("SacredUpperBeacon", "lightstream", solid=False)
    beam.beam((-20.94, 7.25, 11.86), (-20.94, 7.25, 25.29), .28, .32)
    fall = scene.batch("SacredFalls", "cascade", solid=False)
    for x, y, height, wid in ((-24.05, -1.96, 13.6, 2.74), (24.2, 17.6, 15.4, 2.17)):
        for i in range(13):
            split = x + wid * (i / 12 - .5)
            fall.beam((split, y - 2.35, -.20), (split + .14 * math.sin(i), y + 1.06, height + .23 * math.cos(i)),
                      .118 + .032 * (i % 3), .081)


def xutian_palace(scene):
    route = scene.layout.route
    approach = scene.batch("XutianApproach", "palace-cut-stone")
    approach.loft([[(x - 2.1, y, height - .22), (x - 2.1, y, height), (x + 2.1, y, height),
                    (x + 2.1, y, height - .22)] for x, y, height in route[:3]])
    stairs = scene.batch("XutianIceStairs", "palace-ice-stone")
    frost = scene.batch("FrozenStoneTreads", "palace-frost", solid=False)
    for index in range(9):
        front = -17 + index * 5 / 9
        behind = -17 + (index + 1) * 5 / 9
        height = .20 + .76 * (index + 1) / 9
        for target, top, thickness, width in ((stairs, height, .36, 3.62), (frost, height + .018, .035, 3.50)):
            target.box((0, (front + behind) / 2, top - thickness / 2), (width, behind - front, thickness))

    ring = scene.batch("XutianRingWalk", "palace-ice-stone")
    sections = []
    cracks = scene.batch("CrackedCourtyardJoints", "palace-cracks", solid=False)
    for index, (x, y, height) in enumerate(route[3:]):
        following = Vector(route[min(index + 4, len(route) - 1)]) - Vector(route[max(index + 2, 3)])
        across = Vector((-following.y, following.x)).normalized() * (2.10 + .15 * math.sin(index))
        reach = Vector((following.x, following.y)).normalized() * (.6 if index == len(route) - 4 else 0)
        sections.append([(x + s * across.x + reach.x, y + s * across.y + reach.y, height + depth)
                         for s, depth in ((-1, -.46), (-1, 0), (1, 0), (1, -.46))])
    ring.loft(sections)
    for index, (first, last) in enumerate(zip(sections[:-1], sections[1:], strict=True)):
        inner, edge = [Vector(first[side]) for side in (1, 2)], [Vector(last[side]) for side in (1, 2)]
        count = max(1, math.ceil((inner[0] - edge[0]).length / 1.25))
        for part in range(count):
            phase = (part + .37) / count
            a, b = [i.lerp(j, phase) + Vector((0, 0, .018)) for i, j in zip(inner, edge, strict=True)]
            middle = a.lerp(b, .36 + .22 * math.sin(part + index * .72)) + Vector((.11, .2, 0))
            cracks.beam(tuple(a), tuple(middle), .031, .041)
            cracks.beam(tuple(middle), tuple(b), .025, .041)
            for side, border in enumerate((a, b)):
                inward = (middle - border).normalized()
                p = border + inward * (.24 + .15 * math.sin(index + part + side))
                frost.ring_prism(tuple(p - Vector((0, 0, .02))),
                    [(-.42, -.21), (.09, -.33), (.48, -.13), (.23, .21), (-.31, .30)], .032)

    stone = scene.batch("BrokenCourtyardMasonry", "palace-cut-stone")
    trim = scene.batch("RecessedPillarFrames", "palace-trim", solid=False)
    for index, (x, y, width, z, height) in enumerate(((-5.4, 16, 3.7, -.25, 15.6), (5.3, 16.6, 3.51, -.22, 12.4),
            (-11.5, 13.8, 4.6, -.4, 3.0), (-18.7, 4.5, 3.22, -.28, 6.8), (17.3, 13.4, 3.0, -.31, 6.5),
            (-18.0, -8.1, 3.18, -.55, 5.6), (18.5, -11.3, 3.3, -.33, 5.1), (13.7, 20.3, 3.1, -.2, 4.1))):
        depth = width * .72
        for tier, factor in enumerate((1.26, 1.15, 1.04)):
            stone.box((x, y, z + .32 + .53 * tier), (width * factor, depth * factor, .54))
        outline = [(-.50, -.44), (.05, -.51), (.48, -.41), (.54, .17), (.34, .46), (-.49, .42), (-.56, .03)]
        stone.loft([[(x + a * width * scale + shift, y + b * depth * scale,
                     z + altitude + top * (.36 * math.sin(node * 2.3 + index))) for node, (a, b) in enumerate(outline)]
                    for scale, shift, altitude, top in ((1, 0, 1.14, 0), (.92, -.04, height * .61, 0),
                                                          (.81, -.24, height, 1))])
        for side in (-1, 1):
            tx = x + side * width * .33
            trim.beam((tx, y - depth * .464, z + 1.7), (tx - .19, y - depth * .421, z + height - .8), .13, .14)
        for level in (1.72, height * .59):
            trim.box((x, y - depth * .462, z + level), (width * .69, .14, .12))
        if height > 7:
            for tier, width_factor in enumerate((1.06, 1.19, 1.24)):
                stone.box((x - .23, y, z + height - .51 + tier * .31), (width * width_factor, depth * 1.04, .25),
                          -.035 * index, .04 * (index * 2 - 1))

    # 圆坑中留石台和断阶，环绕的连续路线在坑沿上方且不穿过取鼎位置。
    dais = scene.batch("XutianDais", "palace-cut-stone")
    dais.cylinder((0, 1.6, -4.85), 5.22, .68, 19, .04)
    dais.cylinder((0, 1.6, -4.19), 4.28, .74, 19, .04)
    dais.cylinder((0, 1.6, -3.47), 3.18, 1.2, 19, .04)
    for side, angle in enumerate((-2.78, -1.22, .60, 2.27)):
        for step in range(4 + side % 2):
            radius = 3.55 + step * .59
            x, y = math.cos(angle) * radius, 1.6 + math.sin(angle) * radius
            z = -2.82 - step * .32
            stone.box((x, y, z - .17), (1.44 - step * .12, .73, .35), angle - math.pi / 2 + .07 * math.sin(step))
            frost.box((x, y, z + .012), (1.41 - step * .12, .69, .052), angle - math.pi / 2 + .07 * math.sin(step))

    crystal = scene.batch("IceAtFractureEdges", "palace-crystal")
    hanging = scene.batch("HangingRimIcicles", "palace-frost", solid=False)
    frozen_slabs = scene.batch("FrostedScatteredSlabs", "palace-frost", solid=False)
    shaft = scene.batch("BrokenShaftRetainingWall", "palace-cut-stone")
    for index in range(28):
        angle = index * math.tau / 28 + .048 * math.cos(index * 4.2)
        if -1.35 < angle - math.tau < -.92 or 1.2 < angle < 1.8:
            continue
        dx, dy = math.cos(angle), math.sin(angle)
        x = 11.03 * dx + .22 * math.sin(index * 2.8)
        y = 1.6 + 9.68 * dy + .21 * math.sin(index * 4.5)
        top = .17 + .26 * math.cos(index * 2.73)
        angle_perp = angle + math.pi / 2
        span = scene.random.uniform(1.16, 2.65)
        # 挡土石压住坑壁，覆冰和冰挂都留在步行面下方。
        shaft.box((x, y, top - 1.84), (span, .53, 3.68), angle_perp, .055 * math.cos(index))
        if index % 4 != 0:
            frozen_slabs.box((x, y, top + .023), (span * .91, .57, .105), angle_perp)
        for icicle in range(4 + (index % 3)):
            along = (icicle - 2) * span / 5
            px, py = x - .35 * dx - along * dy, y - .35 * dy + along * dx
            length = scene.random.uniform(.20, .83)
            width = scene.random.uniform(.06, .18)
            profile = [(math.cos(part * math.tau / 5), math.sin(part * math.tau / 5)) for part in range(5)]
            hanging.loft([[(px + a * width * scale, py + b * width * scale, top + height * length)
                           for a, b in profile] for scale, height in ((.06, -1), (.59, -.49), (1, .06))])
    for index in range(5):
        x, y = -11.6 + .52 * index, -6.4 + 1.17 * index
        z = .10 - .32 * index
        shaft.box((x, y, z - 1.22), (1.77, .88, 2.44), .30 + .11 * math.sin(index))
        frozen_slabs.box((x, y, z + .03), (1.65, .81, .13), .30 + .11 * math.sin(index))
    rubble = scene.batch("GroundFallenMasonry", "palace-cut-stone", solid=False)
    floating = scene.batch("SuspendedRubble", "palace-cut-stone", solid=False)
    for index in range(42):
        angle = index * math.tau / 42 + .12 * math.sin(index * 3.9)
        radius = scene.random.uniform(6.1, 9.1)
        x, y = math.cos(angle) * radius, 1.6 + math.sin(angle) * radius
        height = scene.random.uniform(.45, 2.36)
        jagged_pillar(scene, crystal, x, y, height * .24, height, lean=.68 * math.cos(angle))
    for index in range(104):
        angle = index * math.tau / 104 + scene.random.uniform(-.13, .12)
        radius = scene.random.uniform(13, 28)
        x, y = math.cos(angle) * radius, math.sin(angle) * radius
        if abs(x) < 2.8 or (9 < x < 16 and -9 < y < 15):
            continue
        width = scene.random.uniform(.27, 2.6)
        height = width * scene.random.uniform(.13, .49)
        rubble.box((x, y, scene.level(x, y) + .22 * height), (width, width * .61, height), angle, .23 * math.cos(index))
        if index % 2 == 0:
            points = ((-.51, -.20), (-.13, -.47), (.38, -.34), (.51, .05), (.19, .38), (-.37, .31))
            frozen_slabs.ring_prism((x + .25, y - .47, scene.level(x + .25, y - .47) + height * .41),
                 [(px * width * .71, py * width * .95) for px, py in points], height * .16)
        if index % 3 == 0:
            jagged_pillar(scene, crystal, x + .38, y, .18 + width * .17, .49 + width * .79, lean=.48)
    for index in range(91):
        angle = index * math.tau / 91 + scene.random.uniform(-.21, .17)
        radius = scene.random.uniform(10.7, 28)
        x, y = math.cos(angle) * radius, 1.6 + math.sin(angle) * radius
        altitude = scene.random.uniform(4.2, 22.4)
        width = scene.random.uniform(.2, 1.9) * (2.0 if index % 17 == 0 else 1)
        if index % 3 == 0:
            floating.box((x, y, altitude), (width, width * .59, width * .53), angle, .8 * math.cos(index))
        else:
            jagged_pillar(scene, floating, x, y, width * .46, width, ground=altitude, lean=width * .62)

    for name, position in XUTIAN_MARKERS.items():
        anchor = bpy.data.objects.new(name, None)
        anchor.location = position
        bpy.context.collection.objects.link(anchor)


XUTIAN_MARKERS = {"Mechanism_IceFlame": (0, 1.6, -2.19), "Mechanism_DingRest": (0, 1.6, -2.18),
                  "Mechanism_DingRaised": (0, 1.6, 6.75), "Mechanism_DingHeld": (0, -8.7, 2.26)}


HUANGLONG_MARKERS = {"Defense_Shield": (0, 3.49, .65), "Defense_Disc": (3.53, -.41, 1.69),
                     "Defense_TowerWest": (-7.8, 6, .64), "Defense_TowerEast": (7.8, 6, .64),
                     "Defense_TowerRear": (6.12, 18.10, .64)}


def huanglong_defense(scene):
    route_sections = scene.layout.route[:6]
    for name, material, points, half_width in (
            ("HuanglongApproach", "border-slate", route_sections[:4], 1.73),
            ("HuanglongBridge", "border-dark", route_sections[3:6], 1.88)):
        mesh = scene.batch(name, material)
        mesh.loft([[(x - half_width, y, z - .34), (x - half_width, y, z), (x + half_width, y, z),
                    (x + half_width, y, z - .34)] for x, y, z in points])
    court = scene.batch("HuanglongCourt", "border-slate")
    court.box((0, 10, .13), (22, 26.1, 1.04))
    slabs = scene.batch("HuanglongCourtFlagstones", "border-carved", solid=False)
    for row in range(12):
        y = -2.50 + row * 2.18
        for col in range(9):
            x = (col - 4) * 2.38
            slabs.box((x, y, .649 + .003 * math.cos(row + col)), (2.30, 2.08, .027))

    parapet = scene.batch("HuanglongBridgeParapet", "border-bronze")
    etching = scene.batch("HuanglongBridgeApron", "border-carved", solid=False)
    for side in (-1, 1):
        x = 1.77 * side
        for i in range(10):
            y = -17.91 + 1.65 * i
            parapet.box((x, y, .86), (.27, .28, .98))
            parapet.box((x, y, 1.38), (.36, .34, .10))
            if i < 9:
                for alt in (.74, 1.15):
                    parapet.box((x, y + .82, alt), (.13, 1.37, .18))
                etching.box((side * 1.84, y + .82, .16), (.115, 1.41, .22))
    support = scene.batch("HuanglongBridgePiers", "border-dark")
    for y in (-15.6, -8.2):
        support.box((0, y, -2.41), (3.42, 1.27, 5.11))

    wall = scene.batch("HuanglongGateWalls", "border-dark")
    moulding = scene.batch("HuanglongGateTrim", "border-carved", solid=False)
    for side in (-1, 1):
        for i in range(5):
            x = side * (3.12 + i * 1.89)
            height = 3.9 + .64 * math.cos(i * .85)
            wall.box((x, 3.51, .65 + height / 2), (1.66, 1.22, height))
            moulding.box((x, 3.49, .65 + height), (1.90, 1.64, .33))
            for face in (-1, 1):
                py = 3.51 + .66 * face
                moulding.beam((x - .68, py, 1.29), (x - .68, py, .57 + height), .17, .064)
                moulding.beam((x + .68, py, 1.29), (x + .68, py, .57 + height), .17, .064)
        wall.box((side * 6.8, 3.55, 2.04), (9.20, .83, 2.78))
        for block in range(10):
            y = 5.2 + block * 1.84
            wall.box((side * 11.19, y, 1.75), (1.24, 1.96, 2.32))
            moulding.box((side * 11.19, y, 2.88), (1.55, 1.88, .25))
    wall.box((0, 3.54, 5.17), (4.78, 1.37, .86))
    moulding.box((0, 3.59, 5.71), (5.08, 1.69, .32))
    stone_help = scene.batch("HuanglongDiscAltar", "border-dark")
    trim = scene.batch("HuanglongDiscAltarTrim", "border-bronze", solid=False)
    x, y, z = HUANGLONG_MARKERS["Defense_Disc"]
    stone_help.cylinder((x, y, .64), .68, .21, 8, .38)
    stone_help.cylinder((x, y, .80), .43, .69, 8, .38)
    stone_help.cylinder((x, y, 1.43), .64, z - 1.44, 8, .38)
    annulus(trim, (x, y, 1.665), .545, .043, .037, 25)

    formations = scene.batch("HuanglongGroundFormations", "formation", solid=False)
    red = scene.batch("HuanglongFireChannels", "ember", solid=False)
    copper = scene.batch("HuanglongChannelRims", "border-bronze", solid=False)
    for side in (-1, 1):
        for i in range(4):
            x, y = side * (2.66 + .31 * math.sin(i)), 8.7 + 3.41 * i
            for radius in (.68, 1.075, 1.21):
                annulus(formations, (x, y, .687), radius, .045, .023, 32)
            for spoke in range(12):
                angle = spoke * math.tau / 12
                a = (x + .78 * math.cos(angle), y + .78 * math.sin(angle), .694)
                b = (x + 1.07 * math.cos(angle + .14), y + 1.07 * math.sin(angle + .14), .694)
                formations.beam(a, b, .047, .028)
        for i in range(23):
            y = 4.80 + i * .79
            x = side * (9.75 + .079 * math.cos(i * 1.23))
            copper.box((x, y, .66), (.31, .72, .14))
            red.box((x, y, .74), (.078 + .051 * math.sin(i * 2.8) ** 2, .71, .054))
    rock = scene.batch("HuanglongMountainSides", "border-dark")
    moss = scene.batch("HuanglongRidgeVegetation", "wet-moss", solid=False)
    for x, y, width, height in ((-10.7, 27.9, 4.6, 12.3), (-5.7, 28.6, 4.9, 15.8),
                                (-.8, 28.1, 3.9, 12.6), (3.8, 26.9, 4.3, 13.2), (8.7, 27.5, 4.0, 15.4)):
        jagged_pillar(scene, rock, x, y, width, height, lean=.84 * math.sin(x))
    for side in (-1, 1):
        for i in range(14):
            x = side * (15.2 + 8.9 * math.sin(i * 2.06) ** 2)
            y = -26.16 + i * 4.18
            width = scene.random.uniform(1.85, 3.71)
            height = scene.random.uniform(6.1, 17.1)
            jagged_pillar(scene, rock, x, y, width, height, lean=scene.random.uniform(-1.36, 1.42))
            for part in range(5):
                a = part * 1.7 + i * .42
                p = (x + width * .55 * math.cos(a), y + width * .53 * math.sin(a),
                     scene.level(x, y) + height * (.48 + .076 * part))
                moss.cylinder(p, width * .43, .49, 7, part * .45)

    for name, position in HUANGLONG_MARKERS.items():
        anchor = bpy.data.objects.new(name, None)
        anchor.location = position
        bpy.context.collection.objects.link(anchor)


YAN_FORTRESS_MARKERS = {"Yan_Gate": (0, -18, .31), "Yan_River": (0, -4, 1.19), "Yan_Market": (0, 11, .78)}


def yan_eave_detail(tiles, wood, ridge, x, y, z, width, depth, rise):
    # 瓦当贴在可见檐口，椽头露在瓦当下方，屋脊两端独立起翘。
    tile_count = max(13, math.ceil(width / .19))
    for side in (-1, 1):
        edge_y = y + side * depth * .5
        for i in range(tile_count):
            u = (i + .5) / tile_count * 2 - 1
            flare = .42 * (.23 * min(1, abs(u) / .70) + .77 * max(0, (abs(u) - .70) / .30))
            px = x + u * width * .5
            tile_z = z + flare + .046
            tiles.beam((px, edge_y + side * .10, tile_z),
                       (px, edge_y - side * .29, tile_z + .080 + rise * .023), .126, .097)
            wood.beam((px, edge_y + side * .055, tile_z - .166),
                      (px, edge_y - side * .30, tile_z - .121), .079, .099)
        for flank in (-1, 1):
            start = (x + flank * width * .344, edge_y, z + .10)
            tip = (x + flank * width * .504, edge_y + side * .068, z + .47)
            ridge.beam(start, tip, .12, .095)
    for side in (-1, 1):
        crown = z + rise + .086
        ridge.beam((x + side * width * .32, y, crown),
                   (x + side * width * .424, y, crown + .185), .135, .135)


def yan_lantern(glass, lattice, caps, x, y, z, radius, height):
    sides = 12
    profile = ((0, .67), (.15, .88), (.43, 1), (.68, .99), (.88, .85), (1, .64))
    rings = [[(x + radius * fraction * math.cos(i * math.tau / sides),
               y + radius * fraction * math.sin(i * math.tau / sides), z + height * h)
              for i in range(sides)] for h, fraction in profile]
    glass.loft(rings)
    for rib in range(0, sides, 2):
        angle = rib * math.tau / sides
        offset = Vector((.013 * math.cos(angle), .013 * math.sin(angle), 0))
        for a, b in zip(rings, rings[1:]):
            lattice.beam(tuple(Vector(a[rib]) + offset), tuple(Vector(b[rib]) + offset), .011, .010)
    for h in (-.018, height + .004):
        caps.cylinder((x, y, z + h), radius * .73, .027, sides)
    caps.cylinder((x, y, z - .087), radius * .14, .063, 6)


def yan_window(fronts, paper, posts, x, y, z, across, inward):
    def point(u, depth, height):
        return (x + u * across[0] + depth * inward[0],
                y + u * across[1] + depth * inward[1], z + height)

    angle = math.atan2(across[1], across[0])
    fronts.box(point(0, .005, 0), (1.04, .10, 1.28), angle)
    paper.box(point(0, -.063, 0), (.79, .037, .98), angle)
    for u in (-.46, -.24, 0, .24, .46):
        posts.box(point(u, -.10, 0), (.056 if abs(u) < .45 else .086, .063, 1.16), angle)
    for h in (-.55, -.34, .065, .40, .55):
        posts.box(point(0, -.103, h), (.94, .068, .045 if abs(h) < .54 else .078), angle)


def yan_decorated_hall(scene, x, y, ground, width, depth, floors=2, enclosure=True):
    hall(scene, x, y, ground, width, depth, floors, enclosure)
    tiles = scene.batch("YanRoofEaveTiles", "yan-eaves", solid=False)
    trim = scene.batch("YanRoofLacquer", "yan-lacquer", solid=False)
    wood = scene.batch("YanHallJoinery", "yan-aged-timber", solid=False)
    gilt = scene.batch("YanEaveGilt", "yan-brass", solid=False)
    fronts = scene.batch("YanHallFronts", "yan-lime", solid=False)
    paper = scene.batch("YanPaperWindows", "yan-lamp-glass", solid=False)
    lattice = scene.batch("YanWindowLattice", "yan-aged-timber", solid=False)
    for level in range(floors):
        z = ground + .08 + level * 2.72
        span, run = width * .81 ** level, depth * .84 ** level
        yan_eave_detail(tiles, trim, gilt, x, y, z + 2.61, span * 1.24, run * 1.43, span * .175)
        for a in (-.47, -.15, .15, .47):
            for b in (-.43, .38):
                px, py = x + span * a, y + run * b
                wood.box((px, py, z + .17), (.32, .36, .22))
                for i in range(3):
                    trim.box((px, py, z + 2.21 + i * .125), (.31 + .12 * i, .39 + .18 * i, .101))
                gilt.box((px, py, z + 2.16), (.34, .39, .031))
        for side in (-1, 1):
            bar_y = y + side * run * .431
            wood.box((x, bar_y, z + 2.28), (span * 1.05, .32, .10))
            if not enclosure and level == 0:
                continue
            panel_y = y + side * run * .341
            fronts.box((x, panel_y, z + 1.26), (span * .92, .12, 2.14))
            for bay in (-1, 0, 1):
                yan_window(wood, paper, lattice, x + bay * span * .288, panel_y + side * .068,
                           z + 1.37, (1, 0), (0, -side))
            if side * x < 0:
                panel_x = x + side * span * .452
                for bay in (-1, 0, 1):
                    yan_window(wood, paper, lattice, panel_x + side * .131, y + bay * run * .232,
                               z + 1.37, (0, 1), (-side, 0))


def yan_bridge_detail(scene, route):
    wood = scene.batch("YanBridgeJoinery", "yan-aged-timber", solid=False)
    lacquer = scene.batch("YanBridgeLacquer", "yan-lacquer", solid=False)
    brass = scene.batch("YanBridgeBrass", "yan-brass", solid=False)
    light = scene.batch("YanBridgeLighting", "yan-lamp-glass", solid=False)
    stone = scene.batch("YanBridgeFootings", "yan-ashlar", solid=False)
    roof = scene.batch("YanBridgeEaveTiles", "yan-eaves", solid=False)
    for side in (-1, 1):
        x = side * 2.31
        for first, last in zip(route[4:8], route[5:9], strict=True):
            a, b = Vector(first), Vector(last)
            for elevation in (-.11, -.53):
                offset = Vector((x, 0, elevation))
                wood.beam(tuple(a + offset), tuple(b + offset), .28, .24)
                edge = Vector((side * .151, 0, .056))
                lacquer.beam(tuple(a + offset + edge), tuple(b + offset + edge), .057, .064)
            for section in range(1, 5):
                center = a.lerp(b, section / 5)
                light.box((x + side * .165, center.y, center.z - .205), (.041, .29, .072))
        for y, floor in ((-8.44, .82), (-4.16, 1.17), (-.59, .97)):
            footing = x + side * .146
            wood.box((footing, y, floor - .15), (.48, .48, 2.44))
            stone.box((footing, y, -1.09), (.73, .79, .58))
            lacquer.box((footing, y, floor + .23), (.42, .57, 1.34))
            brass.box((footing + side * .23, y, floor + .34), (.062, .24, .27))
            for step in (.18, .48):
                wood.beam((footing - side * .10, y - .77, floor - .63 + step),
                          (footing, y + .61, floor - .24 + step), .17, .17)
        for y in (-6.14, -2.35):
            post_x = side * 2.48
            stone.box((post_x, y, 1.05), (.49, .53, .36))
            lacquer.box((post_x, y, 2.67), (.29, .33, 3.05))
            for i in range(3):
                wood.box((post_x, y, 3.88 + i * .13), (.43 + .19 * i, .48 + .16 * i, .12))
            brass.box((post_x, y, 3.58), (.347, .39, .085))
            brass.beam((post_x, y, 3.34), (post_x, y - .15, 3.09), .054, .056)
            yan_lantern(light, wood, brass, post_x, y - .15, 2.83, .125, .28)
        wood.beam((side * 2.47, -6.57, 4.15), (side * 2.47, -1.91, 4.15), .29, .25)
    for y in (-6.21, -2.29):
        lacquer.beam((-2.68, y, 4.01), (2.68, y, 4.01), .31, .27)
        brass.beam((-2.67, y - .133, 3.98), (2.67, y - .133, 3.98), .074, .059)
    roof.roof((0, -4.25, 4.24), 6.91, 5.71, 1.12)
    brass.beam((-2.88, -4.25, 5.405), (2.88, -4.25, 5.405), .16, .148)
    yan_eave_detail(roof, lacquer, brass, 0, -4.25, 4.24, 6.91, 5.71, 1.12)


def yan_fortress_route(scene):
    route = scene.layout.route
    bridge_specs = (("YanGateRoad", "yan-slate", route[:5], 2.72),
                    ("YanTimberBridge", "wood", route[4:9], 2.26))
    for label, material, points, width in bridge_specs:
        walk = scene.batch(label, material)
        walk.loft([[(x - width, y, z - .38), (x - width, y, z), (x + width, y, z),
                    (x + width, y, z - .38)] for x, y, z in points])
    market_floor = scene.batch("YanMarketCourt", "yan-slate")
    market_floor.box((0, 13.3, .40), (39.9, 22.75, .76))
    pavers = scene.batch("YanStreetPaving", "pavers", solid=False)
    for row in range(15):
        y = 2.87 + row * 1.47
        for index in range(23):
            x = (index - 11) * 1.67 + .22 * (row % 2)
            if abs(x) > 18.7:
                continue
            size = 1.53 + .064 * math.cos(row * 1.76 + index * 1.98)
            pavers.box((x, y, .782 + .006 * math.sin(index * 8 + row)), (size, 1.39, .035),
                       .015 * math.sin(row + index * 3))

    river = scene.batch("YanRiverWater", "yan-river", solid=False)
    river.box((0, -4.78, -.49), (58, 7.06, .054), .057)
    quay = scene.batch("YanRiversideStones", "yan-ashlar")
    piers = scene.batch("YanTimberPiles", "fallen-bark")
    plank = scene.batch("YanBridgePlanks", "auburn", solid=False)
    rails = scene.batch("YanBridgeRails", "red")
    for side in (-1, 1):
        for segment in range(17):
            x = (segment - 8) * 3.1
            if side == 1 and abs(x) < 3.5:
                continue
            y = -4.78 + .05 * x + side * 4.01
            quarry_z = -.58 + .059 * math.sin(segment * 2.9)
            quay.box((x, y, quarry_z), (3.04, .73, 1.24), .05)
        for y in (-8.36, -4.25, -.61):
            x = side * 1.87
            piers.box((x, y, -.15), (.56, .68, 1.91))
            piers.beam((x, y - .82, -.53), (x, y + .27, .82), .24, .22)
        for first, last in zip(route[4:8], route[5:9], strict=True):
            a, b = Vector(first), Vector(last)
            for level in (.35, .83):
                offset = Vector((side * 2.19, 0, level))
                rails.beam(tuple(a + offset), tuple(b + offset), .161, .173)
            for section in range(3):
                point = a.lerp(b, section / 3) + Vector((side * 2.19, 0, .48))
                rails.box(tuple(point), (.23, .24, 1.01))
                rails.box(tuple(point + Vector((0, 0, .53))), (.29, .27, .12))
    for index in range(37):
        y = -9.89 + index * .323
        pair = next((a, b) for a, b in zip(route[4:8], route[5:9], strict=True) if a[1] <= y <= b[1])
        a, b = pair
        z = a[2] + (b[2] - a[2]) * (y - a[1]) / (b[1] - a[1])
        plank.box((0, y, z + .013), (4.27, .30, .048), .008 * math.sin(index))
    yan_bridge_detail(scene, route)

    wall = scene.batch("YanGateWalls", "yan-ashlar")
    dark = scene.batch("YanGateCornice", "yan-slate", solid=False)
    stonework = scene.batch("YanGateStoneBands", "yan-ashlar", solid=False)
    jamb = scene.batch("YanGateCarvedWood", "yan-lacquer", solid=False)
    gate_y = -18.34
    for side in (-1, 1):
        wall.box((side * 11.33, gate_y, 2.19), (17.02, 3.08, 4.98))
        wall.box((side * 3.19, gate_y, 2.28), (1.12, 3.56, 5.17))
        for index in range(8):
            x = side * (4.18 + index * 2.01)
            wall.box((x, gate_y + 1.05, 5.25), (1.13, .72, 1.22))
            dark.box((x, gate_y + 1.05, 5.83), (1.29, .82, .19))
        for face in (-1, 1):
            for elevation, depth in ((.35, .24), (4.55, .36), (4.77, .29)):
                stonework.box((side * 11.33, gate_y + face * 1.57, elevation), (17.1, depth, .19))
            for i in range(5):
                stonework.box((side * (5.20 + 2.58 * i), gate_y + face * 1.565, 3.81), (.61, .20, .22))
            for i in range(4):
                jamb.box((side * 2.58, gate_y + face * (1.56 + .019 * i), .74 + .85 * i), (.22, .21, .70))
        yan_decorated_hall(scene, side * 17.7, gate_y + .58, 4.68, 4.83, 4.49, 1, enclosure=False)
    wall.box((0, gate_y, 4.67), (5.92, 3.08, .96))
    dark.box((0, gate_y, 5.32), (7.88, 3.65, .40))
    yan_decorated_hall(scene, 0, gate_y + .03, 5.56, 7.91, 5.33, enclosure=False)
    for face in (-1, 1):
        jamb.box((0, gate_y + 1.73 * face, 4.16), (5.35, .33, .21))
        stonework.box((0, gate_y + 1.59 * face, 4.53), (5.84, .29, .26))
    curtain = scene.batch("YanGateDrapery", "wine-cloth", solid=False)
    for side in (-1, 1):
        for strip in range(13):
            x = side * (2.27 + (strip / 12) * 2.21)
            y = gate_y - 1.71 + .07 * math.cos(strip * 2.41)
            upper = 5.26 + .13 * math.cos(strip * .41)
            lower = 2.53 + .44 * math.sin(strip * .53)
            curtain.beam((x, y, upper), (x + .20 * side, y + .12, lower), .195, .057)

    lamps = scene.batch("YanLanternGlass", "yan-lamp-glass", solid=False)
    frame = scene.batch("YanLanternFrames", "red", solid=False)
    lattice = scene.batch("YanLatticeLanterns", "yan-aged-timber", solid=False)
    caps = scene.batch("YanLanternCaps", "yan-brass", solid=False)
    for side in (-1, 1):
        for i, y in enumerate((-15.2, -10.5, -7.2, -3.3, 1.58, 5.37, 9.3, 14.75, 18.9, 22.11)):
            x = side * (2.66 if 1 <= i <= 4 else 4.50)
            floor = .50 if y < -10 else .82
            if -7.5 <= y <= -3:
                floor = 1.13
            frame.box((x, y, floor + 1.28), (.16, .18, 2.8))
            end = x - .58 * side
            frame.beam((x, y, floor + 2.69), (end, y, floor + 2.69), .12, .13)
            frame.beam((end, y, floor + 2.69), (end, y, floor + 2.47), .042, .044)
            yan_lantern(lamps, lattice, caps, end, y, floor + 2.12, .178, .38)
    for x in (-2, -1.2, -.4, .4, 1.2, 2):
        drop = .34 * (1 - abs(x) / 2.5)
        yan_lantern(lamps, lattice, caps, x, gate_y + 1.78, 4.04 - drop, .16, .31)
        frame.beam((x, gate_y + 1.75, 4.99), (x, gate_y + 1.75, 4.35 - drop), .044, .049)

    terrace = scene.batch("YanMarketTerraces", "yan-ashlar")
    valance = scene.batch("YanMarketClothEdges", "wine-cloth", solid=False)
    crate = scene.batch("YanMarketCrateBattens", "yan-aged-timber", solid=False)
    for side in (-1, 1):
        for index, y in enumerate((5.5, 9.4, 13.3, 17.34, 21.4)):
            x = side * (6.5 + .43 * math.sin(index * 2.2))
            market_stall(scene, x, y, .78, side, index + (side > 0))
            for strip in range(14):
                px = x - side * (1.46 + .014 * math.cos(strip * 2.27))
                py = y + (strip - 6.5) * .216
                valance.box((px, py, 3.25 + .034 * math.cos(strip * 1.72)),
                            (.071, .226, .26 + .044 * math.sin(strip * 2.87)))
            for i in range(3):
                py = y + 1.36 + .31 * i
                crate.box((x + side * (.61 + .12 * i), py, .97), (.61, .30, .35), .12 * i)
                packed_jar(scene, x + side * 1.22, py, .79, .13 + .015 * i)
        for x0, y, width, depth, height in ((10.3, 4.1, 5.0, 4.7, 1.05), (14.3, 10.2, 5.95, 6.1, 1.78),
                                            (14.5, 17.62, 6.8, 6.9, 2.64), (10.74, 23.69, 5.8, 4.81, 2.88),
                                            (20.5, 19.9, 6.36, 6.01, 3.21)):
            x = side * x0
            terrace.box((x, y, height / 2), (width + .31, depth + .34, height))
            yan_decorated_hall(scene, x, y, height, width, depth)
        yan_decorated_hall(scene, side * 9.6, -10.8, .56, 5.6, 4.7)
        yan_decorated_hall(scene, side * 17.8, -2.24, .71, 5.7, 5.3, enclosure=False)
        yan_decorated_hall(scene, side * 6.35, 27.16, 3.03, 5.49, 4.62, enclosure=False)
    terrace.box((0, 27.78, 1.5), (20.8, 4.72, 3.12))
    for index in range(12):
        rise = .78 + (index + 1) * .184
        terrace.box((0, 21.6 + index * .38, rise / 2), (3.70, .40, rise))
    yan_decorated_hall(scene, 0, 27.8, 3.12, 6.7, 4.53, enclosure=False)
    for name, point in YAN_FORTRESS_MARKERS.items():
        node = bpy.data.objects.new(name, None)
        node.location = point
        bpy.context.collection.objects.link(node)


ASSEMBLERS = dict(zip((layout.id for layout in (*BIOMES, *LANDMARKS, *STAR_SEA_LANDMARKS,
                                               *MULAN_LANDMARKS, *STAR_SEA_PORTS, *TIANNAN_CORE_LANDMARKS,
                                               *SACRED_MOUNTAIN, *XUTIAN_PALACE, *LUOYUN_BREAKTHROUGH, *HUANGLONG_DEFENSE,
                                               *YAN_FORTRESS_ROUTE)),
                      (pine_valley, fortress, swamp, battlefield, sea, holy_mountain, ice_fire, nether,
                       fortress, herb_garden, yellow_maple, ice_fire_trial, spirit_abyss, luoyun_cave,
                       huanglong_formation, coastal_mountain_port, celestial_watergate, tainan_market,
                       shenshou_valley, bloody_forbidden_ring, celestial_sacred_mountain, xutian_palace,
                       luoyun_breakthrough, huanglong_defense, yan_fortress_route), strict=True))


def gltf_coordinates(point):
    x, y, z = point
    return [x, z, -y]


def evidence_frames(layout, catalog):
    result = []
    for asset_id in layout.evidence:
        asset = catalog[asset_id]
        source = asset["evidence_layers"]["原片实证"]
        if source["status"] != "verified":
            raise ValueError(f"缺少通过核验的原片参考：{asset_id}")
        for frames, use in ((source["frames"], "原片参考"), (asset["holdout"]["frames"], "独立留验")):
            if not frames:
                raise ValueError(f"参考或留验为空：{asset_id} {use}")
            for frame in frames:
                if file_sha256(ROOT / frame["file"]) != frame["sha256"]:
                    raise ValueError(f"本地原片帧已变化：{frame['file']}")
                result.append({"asset_id": asset_id, "episode": asset["episode"], "use": use, **frame})
    return result


LANDMARK_MARKERS = {"xutian-inner-hall": XUTIAN_MARKERS, "luoyun-breakthrough": LUOYUN_MARKERS,
                    "huanglong-defense": HUANGLONG_MARKERS, "yan-fortress-route": YAN_FORTRESS_MARKERS}


def landmark_mechanism_anchors(layout):
    positions = {}
    for name, expected in LANDMARK_MARKERS[layout.id].items():
        anchor = bpy.context.scene.objects.get(name)
        if not anchor or anchor.type != "EMPTY" or (anchor.matrix_world.translation - Vector(expected)).length > .001:
            raise ValueError(f"{layout.title} GLB 定位节点缺失或变位：{name}")
        positions[name] = gltf_coordinates(expected)
    return positions


def export_tile(layout, directory, catalog):
    evidence = evidence_frames(layout, catalog)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = TileScene(layout)
    terrain(scene)
    ASSEMBLERS[layout.id](scene)
    scene.finish()
    output = directory / f"{layout.id}.glb"
    bpy.ops.export_scene.gltf(filepath=str(output), export_format="GLB",
                              export_yup=True, export_apply=False, export_cameras=False, export_lights=False)
    checked = verify_export(output, layout.route, layout.required_route_support, layout.flight)
    route = layout.route or tuple((0, y, 0) for y in ROUTE_Y)
    anchor = route[len(route) // 2] if layout.route else (0, -15, 0)
    return {"id": layout.id, "title": layout.title, "scope": layout.scope,
            "file": output.name, "sha256": file_sha256(output), "tile_size_m": 2 * TILE_RADIUS,
            "anchor_gltf": gltf_coordinates(anchor),
            "route_gltf": [gltf_coordinates(point) for point in route],
            "shared_edges_gltf_y_m": boundary_heights(layout.id),
            "evidence": evidence, "reference_features": layout.reference_features,
            "procedural_scope": layout.procedural_scope or "原型地貌、道路与布景全部为程序化试制",
            "reused_lod2": {key: str((BENCHMARKS / key / "lods/LOD2.glb").relative_to(ROOT)) for key in scene.sources},
            **({"flight_gltf": [gltf_coordinates(point) for point in layout.flight]} if layout.flight else {}),
            **({"mechanism_anchors_gltf": landmark_mechanism_anchors(layout)} if layout.id in LANDMARK_MARKERS else {}),
            "verification": checked}


def verify_export(path, route=(), required_route_support=(), flight=()):
    load_glb(path)
    doc = glb_document(path)
    pbr = pbr_check(path, doc, "production")
    if pbr["status"] != "PASS":
        failures = [(row["material"], row["missing"]) for row in pbr["primitives"] if row["missing"] or row["unlit"]]
        raise ValueError(f"{path.name} 缺少可移植的 PBR 贴图：{failures}")
    shapes = set()
    objects = list(bpy.context.scene.objects)
    solids = [obj for obj in objects if obj.type == "MESH" and obj.name.startswith("Solid_")]
    for obj in objects:
        if obj.type != "MESH":
            continue
        if obj.data in shapes:
            continue
        shapes.add(obj.data)
        report = object_mesh_report(obj, 1e-5)
        geo = report["normalized"]
        if report["status"] != "PASS" or geo["inward_components"] or geo["undetermined_components"]:
            raise ValueError(f"{path.name} / {obj.name} 拓扑验收失败：{geo}")
    ground = bpy.context.scene.objects.get("Solid_Terrain")
    if ground is None:
        raise ValueError(f"{path.name} 缺少实体地形")
    walk = verify_walkability(ground, solids, route)
    if required_route_support:
        missing = set(required_route_support) - set(walk["core_route_support"])
        if missing:
            raise ValueError(f"{path.name} 核心路线未经过必验实体：{', '.join(sorted(missing))}")
    if flight:
        walk.update(verify_flight(solids, flight))
    return {"status": "PASS", "mesh_data": len(shapes), "solid_nodes": len(solids),
            "pbr_primitives": len(pbr["primitives"]), "triangles": sum(
                len(face.vertices) - 2 for obj in objects if obj.type == "MESH" for face in obj.data.polygons),
            "closed_meshes": "PASS", "embedded_pbr": "PASS",
            "matched_edges": "PASS", "clear_main_route": "PASS", **walk}


def verify_walkability(ground, solids, route=()):
    world_points = [ground.matrix_world @ vertex.co for vertex in ground.data.vertices]
    for axis in (0, 1):
        for edge in (-TILE_RADIUS, TILE_RADIUS):
            top = {}
            for point in world_points:
                if abs(point[axis] - edge) < 1e-4:
                    span = round(point[1 - axis], 4)
                    top[span] = max(top.get(span, -math.inf), point.z)
            expected = [-TILE_RADIUS + step * (2 * TILE_RADIUS / GRID) for step in range(GRID + 1)]
            if sorted(top) != expected or any(abs(z) > 1e-4 for z in top.values()):
                raise ValueError("导出后的地形边界顶点无法按 64 米范围无缝拼接")
    if route:
        return verify_core_route(solids, route)
    obstacles = [obj for obj in solids if obj != ground]
    downward = Vector((0, 0, -1))
    inverse_ground = ground.matrix_world.inverted()
    local_down = inverse_ground.to_3x3() @ downward
    cast_obstacles = [(obj, obj.matrix_world.inverted()) for obj in obstacles]
    for x in (-.34, 0, .34):
        for y in range(ROUTE_Y[0], ROUTE_Y[-1] + 1):
            foot = Vector((x, y, 2))
            hit, point, _, _ = ground.ray_cast(inverse_ground @ foot, local_down, distance=3 * local_down.length)
            if not hit or abs((ground.matrix_world @ point).z) > 1e-4:
                raise ValueError(f"导出后的主路线没有连续可踏地面：{x}, {y}")
            for obj, inverse in cast_obstacles:
                direction = inverse.to_3x3() @ downward
                hit, _, _, _ = obj.ray_cast(inverse @ Vector((x, y, 1.84)), direction,
                                            distance=1.78 * direction.length)
                if hit:
                    raise ValueError(f"导出后的主路线被实体占用：{obj.name} @ {x}, {y}")
    return {}


def verify_core_route(solids, route):
    downward = Vector((0, 0, -1))
    upward = -downward
    meshes = []
    for obj in solids:
        world = [obj.matrix_world @ vertex.co for vertex in obj.data.vertices]
        mesh = BVHTree.FromPolygons(world, [face.vertices for face in obj.data.polygons])
        meshes.append((obj.name, mesh))

    sampled = 0
    distance = max_step = 0.0
    support = set()
    for (x0, y0, z0), (x1, y1, z1) in zip(route[:-1], route[1:], strict=True):
        reach = math.hypot(x1 - x0, y1 - y0)
        dx, dy = (x1 - x0) / reach, (y1 - y0) / reach
        distance += reach
        segments = math.ceil(reach / .24)
        previous = [None] * 3
        for index in range(segments + 1):
            phase = index / segments
            height = z0 + phase * (z1 - z0)
            for line, across in enumerate((-.34, 0, .34)):
                x = x0 + phase * (x1 - x0) + across * dy
                y = y0 + phase * (y1 - y0) - across * dx
                position = Vector((x, y, height + .43))
                walkable = []
                for name, mesh in meshes:
                    point, normal, _, _ = mesh.ray_cast(position, downward, .91)
                    if point is not None and normal.z > .66:
                        walkable.append((point.z, name))
                if not walkable:
                    raise ValueError(f"核心路线缺少可走地面 @ {x:.2f}, {y:.2f}")
                base, name = max(walkable)
                if previous[line] is not None:
                    delta = abs(base - previous[line])
                    if delta > .205:
                        raise ValueError(f"核心路线台阶过高 {delta:.2f} m @ {x:.2f}, {y:.2f}")
                    max_step = max(max_step, delta)
                previous[line] = base
                support.add(name)
                for name, mesh in meshes:
                    high, _, _, _ = mesh.ray_cast(Vector((x, y, base + 1.79)), downward, 1.74)
                    low, _, _, _ = mesh.ray_cast(Vector((x, y, base + .05)), upward, 1.74)
                    if high is not None or low is not None:
                        raise ValueError(f"核心路线通行净高受阻：{name} @ {x:.2f}, {y:.2f}")
                sampled += 1
    return {"core_route_m": round(distance, 3), "core_route_samples": sampled,
            "core_route_max_step_m": round(max_step, 3), "core_route_support": sorted(support)}


def verify_flight(solids, flight):
    lowest = min(point[2] for point in flight)
    height_change = max(point[2] for point in flight) - lowest
    if len(flight) < 4 or lowest <= 2 or height_change < 10:
        raise ValueError("城内航线必须至少含四点、最低点高于 2 米且升降至少 10 米")
    height, radius = 1.84, .34
    candidates = [obj for obj in solids if obj.type == "MESH"]
    vertices, faces = [], []
    for obj in candidates:
        start = len(vertices)
        vertices.extend(obj.matrix_world @ vertex.co for vertex in obj.data.vertices)
        faces.extend(tuple(start + index for index in face.vertices) for face in obj.data.polygons)
    geometry = BVHTree.FromPolygons(vertices, faces)
    clearance = math.inf
    distance = samples = 0
    stride = .17
    for a, b in zip(flight[:-1], flight[1:], strict=True):
        start, end = Vector(a), Vector(b)
        reach = (end - start).length
        distance += reach
        segments = math.ceil(reach / stride)
        for s in range(segments + 1):
            foot = start.lerp(end, s / segments)
            for i in range(12):
                height_along = radius + (height - 2 * radius) * i / 11
                center = foot + Vector((0, 0, height_along))
                position, normal, _, nearest = geometry.find_nearest(center)
                if nearest <= radius and (center - position).dot(normal) < -1e-5:
                    raise ValueError(f"城内航线进入实体内：{tuple(center)}")
                clearance = min(clearance, nearest - radius)
            samples += 1
    # 点间误差按沿程半步长及胶囊轴半步长扣除。
    margin = math.hypot(stride / 2, (height - 2 * radius) / 22)
    if clearance <= margin:
        raise ValueError(f"城内航线胶囊净空不足：保守余量 {clearance - margin:.2f} 米")
    return {"flight_m": round(distance, 3), "flight_samples": samples,
            "flight_height_change_m": round(height_change, 3),
            "flight_min_capsule_clearance_m": round(clearance - margin, 3)}


def write_manifest(layouts, directory, name, catalog):
    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".build-", dir=directory) as temp_dir:
        staged = Path(temp_dir)
        entries = []
        for layout in layouts:
            entry = export_tile(layout, staged, catalog)
            entries.append(entry)
            print(f"{layout.title} GLB 验证通过 {entry['sha256'][:12]}，{entry['verification']['triangles']} 三角面", flush=True)
        manifest = staged / "manifest.json"
        manifest.write_text(json.dumps({"tile_size_m": 2 * TILE_RADIUS, name: entries}, ensure_ascii=False,
                                      indent=2) + "\n", encoding="utf-8")
        for entry in entries:
            file = entry["file"]
            (staged / file).replace(directory / file)
        manifest.replace(directory / manifest.name)


def verify_manifest(directory, name, layouts, catalog):
    payload = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    layouts = {layout.id: layout for layout in layouts}
    if [entry["id"] for entry in payload[name]] != list(layouts):
        raise ValueError(f"地块清单缺项、重复或顺序不符：{directory}")
    for entry in payload[name]:
        layout = layouts[entry["id"]]
        if entry["file"] != f"{layout.id}.glb" or entry["scope"] != layout.scope:
            raise ValueError(f"地块文件名或取证范围与目录不一致：{layout.id}")
        path = directory / f"{layout.id}.glb"
        if file_sha256(path) != entry["sha256"]:
            raise ValueError(f"GLB 指纹与清单不一致：{path}")
        if evidence_frames(layout, catalog) != entry["evidence"]:
            raise ValueError(f"原片参考或独立留验与当前目录不一致：{entry['id']}")
        route = layout.route or tuple((0, y, 0) for y in ROUTE_Y)
        if entry["route_gltf"] != [gltf_coordinates(point) for point in route]:
            raise ValueError(f"图块清单巡游路线与 Blender 验收路线不一致：{entry['id']}")
        if entry.get("flight_gltf", []) != [gltf_coordinates(point) for point in layout.flight]:
            raise ValueError(f"图块清单航线与 Blender 验收航线不一致：{entry['id']}")
        result = verify_export(path, layout.route, layout.required_route_support, layout.flight)
        if layout.id in LANDMARK_MARKERS and entry.get("mechanism_anchors_gltf") != landmark_mechanism_anchors(layout):
            raise ValueError(f"机关清单与 Blender 重导入节点不一致：{entry['id']}")
        print(f"{entry['id']} {json.dumps(result, ensure_ascii=False)}", flush=True)


def render_previews(layout, directory):
    source = directory / f"{layout.id}.glb"
    load_glb(source)
    target = directory / "previews" / layout.id
    target.mkdir(parents=True, exist_ok=True)
    scene = bpy.context.scene
    world = bpy.data.worlds.new("PreviewWorld")
    world.use_nodes = True
    background = world.node_tree.nodes.get("Background")
    background.inputs["Color"].default_value = (.44, .53, .68, 1)
    background.inputs["Strength"].default_value = .64
    scene.world = world
    sunlight = bpy.data.lights.new("PreviewSun", "SUN")
    sun = bpy.data.objects.new("PreviewSun", sunlight)
    scene.collection.objects.link(sun)
    sunlight.energy = 2.5
    sunlight.angle = .15
    sun.rotation_euler = (.47, -.64, -.50)
    lens = bpy.data.cameras.new("PreviewLens")
    camera = bpy.data.objects.new("PreviewCamera", lens)
    scene.collection.objects.link(camera)
    scene.camera = camera
    lens.lens = 33
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 10
    scene.cycles.use_denoising = True
    scene.render.threads_mode = "FIXED"
    scene.render.threads = 4
    scene.render.resolution_x, scene.render.resolution_y = 1024, 576
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    approach = {
        "yan-clan-fortress": ((0, -16, 5.2), (0, 10, 4.65)),
        "hundred-herb-garden": ((2.6, -15, 4.7), (-4.2, 2.2, 2.43)),
        "yellow-maple-terrace": ((-2.4, -4.5, 5.8), (0, 11, 4.1)),
        "ice-fire-trial": ((0, -17.8, 5.24), (0, 19.1, 3.39)),
        "spirit-abyss": ((.64, -16.7, 2.36), (0, 17.8, 3.10)),
        "luoyun-seclusion-cave": ((.10, -4.48, 2.87), (0, 12.12, 1.72)),
        "huanglong-formation": ((29.3, -9.7, 31.3), (0, 11.3, .3)),
        "coastal-mountain-port": ((-13.5, -24.1, 8.36), (0, 13.03, 5.42)),
        "celestial-city-watergate": ((-9.8, -18.3, 4.36), (0, 16.1, 8.12)),
        "tainan-market": ((.45, -15, 2.95), (.28, 16.39, 5.51)),
        "shenshou-valley": ((1.59, -10.48, 6.25), (0, 10.5, 3.41)),
        "bloody-forbidden-ring": ((1.04, -22.4, 2.36), (3.1, -2.8, 2.5)),
        "celestial-sacred-mountain": ((-3.57, -25.4, 3.22), (4.61, 11.13, 6.07)),
        "xutian-inner-hall": ((-2.7, -22.8, 4.49), (0, 11.4, 5.75)),
        "luoyun-breakthrough": ((1.3, -5.7, 2.5), (0, 10.4, 1.54)),
        "huanglong-defense": ((-3.85, -17.8, 3.95), (0, 3.6, 2.1)),
        "yan-fortress-route": ((-3.4, -15.4, 4.25), (0, -3.86, 1.18)),
    }
    views = [("overview", (34, -42, 49), (0, 4, 1), 37)]
    if layout.id in approach:
        position, look = approach[layout.id]
        views.append(("approach", position, look, 37))
    if layout.id == "yellow-maple-terrace":
        views.append(("terrace", (0, 12.3, 3.68), (0, .6, 1.92), 31))
    if layout.id == "ice-fire-trial":
        views.extend((("ice-gate", (-11.32, 6.1, 2.7), (-10.9, 21.6, 3.62), 34),
                      ("fire-gate", (12.0, 6.1, 2.7), (12.1, 21.6, 3.62), 34)))
    if layout.id == "xutian-inner-hall":
        views.extend((("ring-pit", (11.2, -11, 8.9), (0, 2.7, -.4), 28),
                      ("broken-pillars", (-11.4, 4.1, 3.3), (3.8, 17, 8.2), 32)))
        preview_lamp(scene, (0, 2.4, 1.6), (.25, .73, 1), 960, 2.2)
    if layout.id == "luoyun-breakthrough":
        views.extend((("garden", (4.4, -28.5, 7.3), (-4.2, -17.9, 1.3), 30),
                      ("water-court", (2.1, .92, 3.3), (0, 10.4, 1.5), 29)))
        preview_lamp(scene, (-3.2, 8.4, 4.6), (.30, .61, 1), 1640, 4.8)
        preview_lamp(scene, (6.7, 12.2, 3.3), (.44, .77, 1), 760, 2.6)
        preview_lamp(scene, (-5.4, 15.3, 1.7), (1, .58, .27), 240, .75)
    if layout.id == "huanglong-defense":
        views.append(("frontline", (-10.4, 27.42, 15.2), (0, 5.1, 1.1), 35))
        preview_lamp(scene, (1.4, 3.4, 3.3), (.26, .64, 1), 1620, 3.2)
    if layout.id == "yan-fortress-route":
        views.extend((("market", (6.2, 2.7, 6.82), (0, 15.1, 2.20), 29),
                      ("gate", (5.63, -27.4, 5.54), (0, -18.20, 5.01), 31)))
    if layout.id == "luoyun-seclusion-cave":
        views.append(("omen", (29.5, -3.8, 5.55), (18.1, 18.7, 8.93), 34))
    if layout.id == "celestial-city-watergate":
        views.append(("tower", (23.08, -6.98, 22.37), (0, 22.1, 14.05), 44))
        views.append(("cascade", (-31, 4.12, 4.30), (-24.8, 20.02, 7.14), 33))
    if layout.id == "coastal-mountain-port":
        views.append(("quay", (-18.6, 6.0, 2.52), (17.0, 6.03, 1.98), 36))
    if layout.id == "tainan-market":
        views.extend((("stalls", (-1.23, -7.9, 2.60), (4.84, 3.47, 1.70), 32),
                      ("tower", (0, 19.0, 2.16), (.11, 13.3, 1.31), 29)))
        preview_lamp(scene, (0, 16.0, 15.6), (1, .53, .20), 870, 3.2)
        preview_lamp(scene, (0, 9.3, 6.8), (1, .42, .19), 515, 2.5)
        preview_lamp(scene, (0, 18.1, 2.53), (1, .58, .31), 75, .43)
        for side in (-1, 1):
            for y in (-15.8, -11.1, -6.3, -1.73, 2.90, 7.4, 11.0):
                preview_lamp(scene, (side * 4.6, y, 2.25), (1, .57, .24), 90, .41)
    if layout.id == "shenshou-valley":
        views.extend((("ravine", (-2.5, -15.8, 2.42), (6.2, -4.7, 4.19), 32),
                      ("apothecary", (0, 16.39, 2.05), (-.8, 21.64, 1.43), 27)))
        preview_lamp(scene, (0, 18.3, 2.78), (1, .69, .36), 85, .52)
    if layout.id == "bloody-forbidden-ring":
        views.extend((("ravine", (1.21, -4.05, 2.49), (6.63, -.08, .40), 30),
                      ("lookout", (-.16, 12.39, 2.48), (1.8, -.43, 2.36), 34)))
        preview_lamp(scene, (5.5, .4, 7.6), (.34, .68, .95), 1340, 2.7)
    if layout.id == "celestial-sacred-mountain":
        views.extend((("residential", (16.39, 2.11, 5.82), (18.94, 13.35, 6.50), 32),
                      ("bridge", (1.09, 5.40, 3.11), (-1.54, 19.69, 6.31), 30),
                      ("terrace", (-13.21, 13.78, 12.5), (-20.25, 9.13, 9.40), 34)))
        preview_lamp(scene, (-21.31, 7.43, 11.59), (.42, .71, .99), 1035, 1.98)
    if layout.route:
        views.append(("plan", (0, 0, 61.8), (0, 0, 0), 40))
    cavern_lights = {
        "ice-fire-trial": ((.31, .41, .59), .34, .44),
        "spirit-abyss": ((.62, .67, .73), .59, .75),
        "luoyun-seclusion-cave": ((.18, .31, .52), .46, .37),
        "huanglong-formation": ((.16, .34, .28), .47, .38),
        "tainan-market": ((.16, .23, .43), .40, .38),
        "bloody-forbidden-ring": ((.27, .43, .57), .65, .66),
    }
    if layout.id in cavern_lights:
        sky, ambient, sun_strength = cavern_lights[layout.id]
        background.inputs["Color"].default_value = (*sky, 1)
        background.inputs["Strength"].default_value = ambient
        sunlight.energy = sun_strength
    if layout.id == "ice-fire-trial":
        preview_lamp(scene, (-10.88, 19.4, 4.08), (0.32, .71, 1), 1350, 2.4)
        preview_lamp(scene, (12.54, 19.6, 3.26), (1, .28, .10), 1250, 2.1)
    if layout.id == "luoyun-seclusion-cave":
        preview_lamp(scene, (-6.3, 8.4, 5.58), (.34, .64, 1), 1100, 2.37)
        preview_lamp(scene, (7.9, 13.9, 7.62), (.40, .75, 1), 960, 1.98)
        preview_lamp(scene, (0, -1.8, 6.6), (.41, .60, .94), 640, 2.9)
        for x, y in ((-5.8, 17.4), (8.7, 5.9), (5.3, 18.7), (-8.5, 4.4)):
            preview_lamp(scene, (x, y, 1.1), (1, .64, .31), 64, .37)
    if layout.id == "spirit-abyss":
        preview_fog((0, 10, 4.0), (58, 41, 14.5), (.60, .68, .77), .035)
    if layout.id == "huanglong-formation":
        preview_fog((0, 11.7, 2.31), (52, 30, 5.49), (.33, .68, .49), .026)
    if layout.id == "bloody-forbidden-ring":
        preview_fog((0, -2.8, 1.9), (44, 32, 4.62), (.41, .59, .67), .021)
    for label, position, look, millimeters in views:
        if label == "approach" and layout.id == "yan-clan-fortress":
            sunlight.energy = .17
            background.inputs["Strength"].default_value = .29
            warm = (1, .58, .30)
            preview_lamp(scene, (0, -10.8, 6.2), warm, 460, 2.45)
            for side in (-1, 1):
                for y in (-12, -7.75, -2.85, 9.25):
                    preview_lamp(scene, (side * 4.82, y, 2.55 if y < 0 else 4.15), warm, 105, .68)
        lens.lens = millimeters
        camera.location = position
        if label == "plan":
            lens.type = "ORTHO"
            lens.ortho_scale = 68
            camera.rotation_euler = (0, 0, 0)
            scene.render.resolution_x = scene.render.resolution_y = 768
            sunlight.energy = 1.9
        else:
            camera.rotation_euler = (Vector(look) - camera.location).to_track_quat("-Z", "Y").to_euler()
        scene.render.filepath = str(target / f"{label}.png")
        bpy.ops.render.render(write_still=True)
    (target / "source-sha256.txt").write_text(file_sha256(source) + "\n", encoding="ascii")


def preview_lamp(scene, position, color, energy, radius):
    light = bpy.data.lights.new("Preview Lamp", "POINT")
    light.color = color
    light.energy = energy
    light.shadow_soft_size = radius
    obj = bpy.data.objects.new(light.name, light)
    scene.collection.objects.link(obj)
    obj.location = position


def preview_fog(center, size, color, density):
    bpy.ops.mesh.primitive_cube_add(size=1, location=center)
    fog = bpy.context.object
    fog.name = "Preview Fog"
    fog.scale = size
    material = bpy.data.materials.new("Preview Fog")
    material.use_nodes = True
    tree = material.node_tree
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    scatter = tree.nodes.new("ShaderNodeVolumeScatter")
    scatter.inputs["Density"].default_value = density
    scatter.inputs["Color"].default_value = (*color, 1)
    scatter.inputs["Anisotropy"].default_value = .28
    tree.links.new(scatter.outputs["Volume"], output.inputs["Volume"])
    fog.data.materials.append(material)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--set", choices=("all", *(group[0] for group in GROUPS)), default="all")
    parser.add_argument("--only", choices=tuple(ASSEMBLERS), help="单个资产试制，只写独立试制目录")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preview", action="store_true", help="对已经导出的素材生成 CPU 预览")
    mode.add_argument("--verify", action="store_true", help="复验清单原片、GLB 指纹、碰撞地形和贴图")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    if args.verify and args.only:
        parser.error("--verify 按 --set 核验整套清单")
    catalogs = [PILOT_CATALOG, CATALOG]
    for local_catalog in (TIANNAN_CORE_EVIDENCE, SACRED_MOUNTAIN_EVIDENCE, XUTIAN_PALACE_EVIDENCE,
                          LUOYUN_BREAKTHROUGH_EVIDENCE, HUANGLONG_DEFENSE_EVIDENCE):
        if local_catalog.is_file():
            catalogs.insert(0, local_catalog)
    catalog = {asset["asset_id"]: asset for path in catalogs
               for asset in json.loads(path.read_text(encoding="utf-8"))["assets"]}
    for kind, layouts, directory, name in GROUPS:
        if args.verify:
            if args.set in (kind, "all"):
                verify_manifest(directory, name, layouts, catalog)
        elif args.preview:
            for layout in layouts:
                if (args.only == layout.id) or (not args.only and args.set in (kind, "all")):
                    render_previews(layout, directory)
        elif args.only:
            chosen = [layout for layout in layouts if layout.id == args.only]
            if chosen:
                write_manifest(chosen, directory / "probes" / args.only, name, catalog)
        elif args.set in (kind, "all"):
            write_manifest(layouts, directory, name, catalog)


if __name__ == "__main__":
    main()
