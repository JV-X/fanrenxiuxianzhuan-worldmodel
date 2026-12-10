"""将已经完成独立场动作验收的核心角色暂存至合体场。"""
import hashlib
import json

CHARACTERS = (
    ("wang-chan", "王蝉", "yan-fortress-route",
     "s4_batch1_tiannan/character-boards/wang-chan",
     "rig-painted-v3/WangChan-rigged-whitebox.glb", "robe-final-front"),
    ("ling-xiao-feng", "凌啸风", "celestial-sacred-mountain",
     "s4_batch2_xinghai/character-boards/twin-saints/source-completed/ling-xiao-feng",
     "rig-candidate/mobility-v3/lod/LOD0.glb", "next-v2-front"),
    ("yuan-yao", "元瑶", "ice-fire-trial",
     "s4_batch2_xinghai/character-boards/yuan-yao",
     "material-local-v3/hem-rebuild/YuanYao-rig-lining-slit-v11.glb", "gate-b-final-front"),
    ("yin-yue", "银月人形", "luoyun-breakthrough",
     "s4_batch3_mulan/character-boards/yin-yue",
     "rig/local-sleeve-boot-study/garment-pass/YinYueLOD0-garment-hair-clean.glb", "gate-b-front"),
    ("yin-yue-spirit", "银月器灵", "xutian-inner-hall",
     "s4_batch3_mulan/character-boards/yin-yue/spirit",
     "rig-v2/rigged.glb", "gate-b-foot-front"),
)

def prepare_core_characters(root, imports):
    rows = []
    for ident, title, site, folder, model, receipt in CHARACTERS:
        source = root / "assets/production" / folder
        payload = (source / model).read_bytes()
        sha = hashlib.sha256(payload).hexdigest()
        checked = json.loads((source / "gameplay-check" / receipt / "summary.json").read_text())
        if not (checked["source_sha256"] == sha and checked["ground_check_passed"]
                and checked["palm"]["hits"] == 1 and checked["palm"]["missHp"] == 100):
            raise ValueError(f"{title} 的独立动作实机和合体输入不一致。")
        asset = f"core-{ident}"
        (imports / f"{asset}.glb").write_bytes(payload)
        rows.append({"model": asset, "title": title, "site": site, "sha256": sha})
    wen_qing = root / "assets/production/s4_batch2_xinghai/character-boards/twin-saints/source-completed/wen-qing/rig-candidate"
    model = wen_qing / "waist-smooth/lods/LOD0.glb"
    report = json.loads((wen_qing / "gameplay-check/full-b-lod0-03/gameplay.json").read_text())
    payload = model.read_bytes()
    digest = hashlib.sha256(payload).hexdigest()
    if not (report["sourceSha256"] == digest and report["captured"] and report["graphics"] == "Metal"
            and report["frames"] == 313 and report["palm"]["hits"] == 1 and report["palm"]["missHp"] == 100):
        raise ValueError("温青的独立动作实机和合体输入不一致。")
    (imports / "core-wen-qing.glb").write_bytes(payload)
    rows.append({"model": "core-wen-qing", "title": "温青", "site": "celestial-city-watergate", "sha256": digest})
    return rows
