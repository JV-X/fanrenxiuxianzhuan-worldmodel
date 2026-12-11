"""从同指纹的独立场回执准备合体角色与动作。"""
import hashlib
import json

MOTIONS = ("idle", "walk", "run", "jump", "sword-swing", "hit-reaction")


CHARACTERS = (
    ("wang-chan", "王蝉", "yan-fortress-route",
     "s4_batch1_tiannan/character-boards/wang-chan",
     "rig-painted-v3/WangChan-rigged-whitebox.glb", "gameplay-check/robe-final-front"),
    ("ling-xiao-feng", "凌啸风", "celestial-sacred-mountain",
     "s4_batch2_xinghai/character-boards/twin-saints/source-completed/ling-xiao-feng",
     "rig-candidate/mobility-v3/lod/LOD0.glb", "gameplay-check/next-v2-front"),
    ("yuan-yao", "元瑶", "ice-fire-trial",
     "s4_batch2_xinghai/character-boards/yuan-yao",
     "material-local-v3/hem-rebuild/YuanYao-rig-lining-slit-v11.glb", "gameplay-check/gate-b-final-front"),
    ("yin-yue", "银月人形", "luoyun-breakthrough",
     "s4_batch3_mulan/character-boards/yin-yue",
     "rig/local-sleeve-boot-study/garment-pass/YinYueLOD0-garment-hair-clean.glb", "gameplay-check/gate-b-front"),
    ("yin-yue-spirit", "银月器灵", "xutian-inner-hall",
     "s4_batch3_mulan/character-boards/yin-yue/spirit",
     "rig-v2/rigged.glb", "gameplay-check/gate-b-foot-front"),
    ("qu-hun", "曲魂", "tainan-market", "s4_batch2_xinghai/character-boards/qu-hun",
     "rig/closeup-v6/QuHun-rigged.glb", "gameplay-check-closeup-v6/metal-front"),
    ("zi-ling", "紫灵", "coastal-mountain-port", "s4_batch2_xinghai/character-boards/zi-ling",
     "rig-appearance-v4/ZiLing-P2-rigged.glb", "rig-appearance-v4/gameplay-check/metal-front-final"),
    ("ji-yin-ancestor", "极阴", "outer-sea-transport-hall-ep121",
     "s4_batch2_xinghai/character-boards/ji-yin-ancestor",
     "rig-appearance-v10/JiYin-rigged.glb", "rig-appearance-v10/gameplay-check/metal-front-v10"),
    ("nan-gong-wan", "南宫婉", "yellow-maple-terrace",
     "s4_batch3_mulan/character-boards/nan-gong-wan/rig-p2-studio-v3",
     "rigged.glb", "gameplay-check/front-drape-surface"),
    ("li-feiyu", "厉飞雨", "shenshou-valley",
     "s4_batch1_tiannan/character-boards/li-feiyu/rig-p2-studio-v3",
     "rigged.glb", "gameplay-check-drape/continuation-front"),
    ("xuan-gu", "玄骨", "spirit-abyss",
     "s4_batch2_xinghai/character-boards/xuan-gu/robe-v11-finished",
     "lod-technical/LOD0.glb", "gameplay-offscreen/v11-front"),
    ("bi-shen-shi", "毕神师", "huanglong-defense",
     "s4_batch3_mulan/character-boards/bi-shen-shi",
     "rig-local-v4/BiShenShi-rigged.glb", "gameplay-check-v4-drape/motion-physical-final-front"),
    ("ku-yao", "窟耀", "ancient-battlefield",
     "s4_batch3_mulan/character-boards/ku-yao",
     "rig-local-v4/KuYao-rigged.glb", "gameplay-check-v4-drape/motion-physical-final-front"),
)


def prepare_core_characters(root, imports):
    rows = []
    resource = root / "assets/production/s0_benchmarks/unity-input/Motions"
    motion_data = {name: (resource / f"{name}.fbx").read_bytes() for name in MOTIONS}
    motion_hashes = {name: hashlib.sha256(data).hexdigest() for name, data in motion_data.items()}
    for ident, title, site, folder, model, receipt in CHARACTERS:
        source = root / "assets/production" / folder
        payload = (source / model).read_bytes()
        sha = hashlib.sha256(payload).hexdigest()
        checked = json.loads((source / receipt / "summary.json").read_text())
        if not (checked["source_sha256"] == sha and checked["ground_check_passed"]
                and checked["palm"]["hits"] == 1 and checked["palm"]["targetHp"] == 76
                and checked["palm"]["missHp"] == 100 and checked["camera_occluded_frames"] == 0
                and checked["clip_hashes"] == motion_hashes):
            raise ValueError(f"{title} 的独立动作实机和合体输入不一致。")
        asset = f"core-{ident}"
        (imports / f"{asset}.glb").write_bytes(payload)
        rows.append({"model": asset, "title": title, "site": site, "sha256": sha})
    wen_qing = root / "assets/production/s4_batch2_xinghai/character-boards/twin-saints/source-completed/wen-qing/rig-candidate"
    model = wen_qing / "waist-smooth/lods/LOD0.glb"
    report = json.loads((wen_qing / "gameplay-check/floor-contact-uniform-lod0/gameplay.json").read_text())
    payload = model.read_bytes()
    digest = hashlib.sha256(payload).hexdigest()
    if not (report["sourceSha256"] == digest and report["captured"] and report["graphics"] == "Metal"
            and report["frames"] == 313 and report["wallBlocked"] and report["palm"]["hits"] == 1
            and report["palm"]["targetHp"] == 76 and report["palm"]["missHp"] == 100
            and report["clipNames"] == list(MOTIONS) and report["clipHashes"] == list(motion_hashes.values())):
        raise ValueError("温青的独立动作实机和合体输入不一致。")
    (imports / "core-wen-qing.glb").write_bytes(payload)
    rows.append({"model": "core-wen-qing", "title": "温青", "site": "celestial-city-watergate", "sha256": digest})
    motions = []
    for name, data in motion_data.items():
        (imports / f"core-{name}.fbx").write_bytes(data)
        motions.append({"name": name, "sha256": motion_hashes[name]})
    return rows, motions
