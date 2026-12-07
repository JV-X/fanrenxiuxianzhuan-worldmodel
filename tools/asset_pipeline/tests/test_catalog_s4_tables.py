import tempfile
import unittest
from pathlib import Path

from tools.asset_pipeline import catalog_s4, catalog_s4_tables


class CatalogTablesTest(unittest.TestCase):
    def test_verified_rows_and_holdout_use_are_queryable_by_time(self):
        rows = catalog_s4_tables.build_tables([{
            "asset_id": "example-village", "category": "地点", "episode": 18,
            "evidence_layers": {"原片实证": {"frames": [{"seconds": 32.0}]}},
            "holdout": {"frames": [{"seconds": 41.0}]},
        }])
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows["landmarks"][0]["asset_id"], "example-village")
        self.assertEqual(rows["characters"], [])
        self.assertEqual([(item["seconds"], item["use"]) for item in rows["timecodes"]], [
            (32.0, "原片实证"), (41.0, "仅验模"),
        ])

    def test_event_retains_name_and_review_in_timecode_table(self):
        rows = catalog_s4_tables.build_tables([{
            "asset_id": "example-event", "name": "回到宗门", "category": "事件", "episode": 153,
            "review": {"limits": "画面覆盖山门外"},
            "evidence_layers": {"原片实证": {"frames": [{"seconds": 120.0}]}},
            "holdout": {"frames": []},
        }])
        self.assertEqual(rows["timecodes"][0]["event"]["name"], "回到宗门")
        self.assertEqual(rows["timecodes"][0]["event"]["review"]["limits"], "画面覆盖山门外")

    def test_same_name_replaced_source_invalidates_whitelist_binding(self):
        with tempfile.TemporaryDirectory() as folder:
            video = Path(folder) / "018 episode.mp4"
            video.write_bytes(b"former edit")
            row = {"asset_id": "example", "source": catalog_s4.source_identity(video)}
            catalog_s4_tables.check_review_source(row, video)
            video.write_bytes(b"new edit")
            with self.assertRaisesRegex(ValueError, "原片.*变化"):
                catalog_s4_tables.check_review_source(row, video)

    def test_final_coverage_identifies_actual_missing_episodes(self):
        episodes = [
            {"episode": 1, "source": "one.mp4", "transcribed": True, "scout_ready": True, "qwen_status": "待回看"},
            {"episode": 61, "source": "sixty-one.mp4", "transcribed": True, "scout_ready": True, "qwen_status": "截断"},
            {"episode": 62, "source": None, "transcribed": False, "scout_ready": False, "qwen_status": "待粗查"},
        ]
        gaps = catalog_s4_tables.coverage_gaps(episodes, verified_episodes={1, 61})
        self.assertEqual(gaps, {
            "缺原片": [62], "缺转写": [62], "缺联系表": [62], "缺粗查": [61, 62], "缺白名单": [62],
        })

    def test_budget_does_not_count_unknown_paid_points_as_zero(self):
        records = [
            {"asset_id": "pilot", "name": "已验收", "episode": 17, "tier": "A", "category": "角色"},
            {"asset_id": "lead", "name": "主角", "episode": 18, "tier": "S", "category": "角色"},
            {"asset_id": "guard", "name": "群演", "episode": 60, "tier": "B", "category": "角色"},
            {"asset_id": "item", "name": "法宝", "episode": 61, "tier": "A", "category": "法宝"},
        ]
        orders = catalog_s4_tables.build_orders(records, {"item": 40})
        self.assertEqual(orders[0]["awaiting_estimate"], ["lead"])
        self.assertIsNone(orders[0]["total_estimated_points"])
        self.assertEqual(orders[0]["orders"][1]["estimated_points"], 0)
        self.assertEqual(orders[1]["total_estimated_points"], 40)
