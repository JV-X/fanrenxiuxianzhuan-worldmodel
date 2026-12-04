"""Unity 接入所依赖的逐步推演与跨平台权重测试。"""

from math import hypot
from pathlib import Path
import unittest

import numpy as np

from stage2.language import LanguageRequestError
from stage4.combat import combat_cases
from stage4.world_model import WorldF
from stage4.world_runtime import WorldSession, roll_world

from runtime.unity_genesis import PortableGenesis
from runtime.unity_service import Service, prepare

ROOT = Path(__file__).resolve().parents[2]
WEIGHTS = ROOT / "stage3/results/v2/genesis_g.safetensors"
F_WEIGHTS = ROOT / "stage4/results/world/world_f.json"


class UnityRuntimeTests(unittest.TestCase):
    def test_summons_arrive_ahead_and_still_trigger_encounter(self):
        service = Service(ROOT)
        start = service.handle({"op": "start", "seed": 37, "conditions": {"spawn_region": "pine_valley"}})
        player = start["snapshot"]["entities"]["han-li"]
        east, _, south = player["position"]
        dx, _, dz = player["direction"]
        length = hypot(dx, dz)
        ahead = (dx / length, dz / length)
        offsets = []
        for request_id, name in enumerate(("召唤南宫婉", "召唤墨蛟"), 1):
            action, = prepare(name)
            action["arrival_direction"] = player["direction"]
            frame = service.handle({"op": "step", "actions": [
                {"kind": "shortcut", "request_id": request_id, "template": [action]},
            ]})
            event, = [event for event in frame["events"] if event["kind"] == "summon_arrival"]
            x, _, z = event["details"]["position"]
            offset = (x - east, z - south)
            forward = sum(a * b for a, b in zip(offset, ahead, strict=True))
            sideways = offset[0] * ahead[1] - offset[1] * ahead[0]
            self.assertGreater(forward, 1.5, name)
            self.assertLess(abs(sideways), forward * 0.6, name)
            offsets.append(sideways)
        self.assertLess(offsets[0] * offsets[1], 0)
        self.assertEqual(frame["snapshot"]["entities"]["mo-jiao"]["death_cause"], "encounter")
        self.assertEqual(sum(event["kind"] == "mo_jiao_encounter" for event in frame["events"]), 1)

    def test_session_keeps_action_conditions_and_trajectory(self):
        model = WorldF.load(F_WEIGHTS)
        initial = next(combat_cases("demo", 1, 8))["initial"]
        actions = [
            {"tick": 1, "kind": "shortcut", "request_id": 1, "template": [
                {"kind": "cast", "spell": "sword_qi", "target": "fox-1", "effort": 0.95},
                {"kind": "wait_for_hit", "spell": "sword_qi", "target": "fox-1", "cast_index": 0},
                {"kind": "set_weather", "scope": "global", "goal": "rain"},
            ]},
            {"tick": 3, "kind": "steer", "throttle": 1, "lift": 0.4},
        ]
        reference = roll_world(model, initial, actions, 4)
        session = WorldSession(model, initial)
        frames, events, applied = [session.initial_frame()["snapshot"]], [], []
        for tick in range(1, 5):
            step = session.step([item for item in actions if item["tick"] == tick])
            frames.append(step["snapshot"])
            events.extend(step["events"])
            applied.extend(step["applied_actions"])
        self.assertEqual(reference["snapshots"], frames)
        self.assertEqual(reference["events"], events)
        self.assertEqual(reference["applied_actions"], applied)
        self.assertIn(("weather_set", 2), [(e["kind"], e["tick"]) for e in events])

    def test_genesis_matches_trained_decoder(self):
        try:
            from stage3.model import GenesisG
        except ImportError:
            self.skipTest("MLX 对照需要 Apple 芯片")
        official = GenesisG.load(WEIGHTS)
        portable = PortableGenesis.load(WEIGHTS)
        inputs = [{"spawn_region": "pine_valley"}, {"ridge_side": "east"}]
        seeds = [37, 159]
        for a, b in zip(official.prior(inputs, seeds), portable.prior(inputs, seeds), strict=True):
            for key in a:
                np.testing.assert_allclose(a[key], b[key], rtol=2e-4, atol=3e-5)

    def test_prepare_extracts_order_and_rejects_unknown_text(self):
        self.assertEqual(prepare("让这里下雨，再朝准星使重剑气"), [
            {"kind": "set_weather", "scope": "current", "goal": "rain"},
            {"kind": "cast", "spell": "sword_qi", "target": "aim", "effort": 0.95},
        ])
        with self.assertRaises(LanguageRequestError):
            prepare("下雨，然后生成不存在的角色")
        self.assertEqual(prepare("朝准星出剑，命中后收雨")[1]["cast_index"], 0)


if __name__ == "__main__":
    unittest.main()
