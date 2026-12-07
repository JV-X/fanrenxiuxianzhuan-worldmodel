"""复核啼魂 Unity 动作验收不会因交接字段缺失而跳过参战动作。"""

import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest

from crying_soul_unity_inputs import prepare


class CryingSoulInputsTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        base = Path(directory.name)
        self.source = base / "source"
        self.source.mkdir()
        self.project = base / "project"
        self.manifest = base / "inputs.json"

    def make_levels(self, combat_levels):
        report = {"levels": {}}
        for lod in range(3):
            names = ["look-and-guard", "tail-sweep"]
            if lod in combat_levels:
                names.append("air-dive-land")
            data = json.dumps({"animations": [{"name": name} for name in names]}).encode()
            data += b" " * (-len(data) % 4)
            data = struct.pack("<4sIII4s", b"glTF", 2, len(data) + 20, len(data), b"JSON") + data
            model = self.source / f"LOD{lod}.glb"
            model.write_bytes(data)
            report["levels"][model.stem] = {"sha256": hashlib.sha256(data).hexdigest(), "triangles": 100,
                                            "bones_blender_xyz_m": dict.fromkeys(map(str, range(23)))}
        (self.source / "beast-report.json").write_text(json.dumps(report), encoding="utf-8")

    def test_combat_is_discovered_without_the_handoff_field(self):
        self.make_levels({0, 1, 2})
        prepare(self.source, self.project, self.manifest)
        data = json.loads(self.manifest.read_text(encoding="utf-8"))
        self.assertEqual([row["combatClip"] for row in data["levels"]], ["air-dive-land"] * 3)

    def test_mixed_combat_and_legacy_models_are_rejected_before_import(self):
        self.make_levels({0, 1})
        with self.assertRaisesRegex(ValueError, "三档 GLB 的动作表不一致"):
            prepare(self.source, self.project, self.manifest)
        self.assertFalse(self.manifest.exists())
        self.assertFalse(self.project.exists())

    def test_old_manifest_cannot_replay_changed_combat_inputs(self):
        self.make_levels({0, 1, 2})
        prepare(self.source, self.project, self.manifest)
        data = json.loads(self.manifest.read_text(encoding="utf-8"))
        for row in data["levels"]:
            row["combatClip"] = ""
        self.manifest.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "请重新构建独立程序"):
            prepare(self.source, self.project, self.manifest, reuse_manifest=True)

    def test_legacy_models_keep_the_two_original_actions(self):
        self.make_levels(set())
        prepare(self.source, self.project, self.manifest)
        data = json.loads(self.manifest.read_text(encoding="utf-8"))
        self.assertEqual([row["combatClip"] for row in data["levels"]], ["", "", ""])
        prepare(self.source, self.project, self.manifest, reuse_manifest=True)


if __name__ == "__main__":
    unittest.main()
