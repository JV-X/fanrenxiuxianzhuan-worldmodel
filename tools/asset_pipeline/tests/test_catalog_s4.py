import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.asset_pipeline import catalog_s4
from tools.asset_pipeline import catalog_s4_review


class EpisodeInventoryTest(unittest.TestCase):
    def test_batch_boundaries_follow_ep_number(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for number in (18, 19, 60, 61, 152, 153, 202):
                (root / f"{number:03} 第{number}集.mp4").touch()
            inventory = catalog_s4.inventory(root)
            self.assertEqual(sorted(inventory), [18, 19, 60, 61, 152, 153, 202])
            self.assertEqual([catalog_s4.batch(n) for n in inventory], [1, 1, 1, 2, 2, 3, 3])

    def test_duplicate_sources_cannot_silently_win(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "018 first.mp4").touch()
            (root / "018 second.mp4").touch()
            with self.assertRaisesRegex(ValueError, "018"):
                catalog_s4.inventory(root)

    def test_missing_source_stays_visible_in_status(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / catalog_s4.SOURCES).mkdir(parents=True)
            rows = catalog_s4.status(root)
            self.assertEqual(len(rows), 202)
            self.assertIsNone(rows[17]["source"])
            self.assertFalse(rows[17]["transcribed"])


class EpisodeReviewTest(unittest.TestCase):
    def test_transcription_alias_opens_novel_candidate_with_time_not_verdict(self):
        with tempfile.TemporaryDirectory() as folder:
            novel = Path(folder)
            (novel / "第二十四章-燕家.txt").write_text("第二十四章\n他去了燕家堡。", encoding="utf-8")
            (novel / "第一千章-往事.txt").write_text("他想起很久以前的燕家堡。", encoding="utf-8")
            (novel / "凡人修仙传小说.txt").write_text("燕家堡", encoding="utf-8")
            hits = catalog_s4_review.find_candidates(
                [{"start": 70.5, "end": 74.0, "text": "这里就是燕家保"}],
                catalog_s4_review.novel_index(novel),
            )
            self.assertEqual(hits, [{
                "term": "燕家堡", "matched": "燕家保", "start": 70.5, "end": 74.0,
                "novel_candidates": ["第二十四章-燕家.txt", "第一千章-往事.txt"],
            }])

    def test_qwen_only_returns_known_cells_and_truncation_cannot_pass(self):
        frames = [{"cell": "A", "seconds": 17.5}]
        reply = {"finish_reason": "stop", "message": {"content": "A|角色|穿浅袍的男子\nZ|地点|石台"}}
        self.assertEqual(catalog_s4_review.parse_review(reply, frames), [
            {"cell": "A", "seconds": 17.5, "category": "角色", "observed": "穿浅袍的男子"},
        ])
        with self.assertRaisesRegex(ValueError, "截断"):
            catalog_s4_review.parse_review({**reply, "finish_reason": "length"}, frames)

    def test_split_review_preserves_existing_cell_names_and_timecodes(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as folder:
            sheet = Path(folder) / "scout.jpg"
            with Image.new("RGB", (1024, 1026)) as image:
                image.paste((230, 0, 0), (0, 0, 1024, 342))
                image.paste((0, 230, 0), (0, 342, 1024, 684))
                image.paste((0, 0, 230), (0, 684, 1024, 1026))
                image.save(sheet)
            frames = [{"cell": chr(65 + i), "seconds": 11.0 * i} for i in range(24)]

            def recognize(path, subset):
                with Image.open(path) as image:
                    self.assertEqual(image.size, (1024, 342))
                    red, green, blue = image.getpixel((120, 120))
                    channel = {"A": red, "I": green, "Q": blue}[subset[0]["cell"]]
                    self.assertGreater(channel, 220)
                return [{"cell": subset[0]["cell"], "seconds": subset[0]["seconds"]}]

            result = catalog_s4_review.review_split_sheet(sheet, frames, recognize)
            self.assertEqual(result, [
                {"cell": "A", "seconds": 0.0}, {"cell": "I", "seconds": 88.0},
                {"cell": "Q", "seconds": 176.0},
            ])

    def test_recovered_s0_status_is_bound_to_the_same_contact_sheet_index(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            originals = root / catalog_s4.SOURCES
            originals.mkdir(parents=True)
            video = originals / "001 sample.mp4"
            video.touch()

            pilot = root / catalog_s4_review.PILOT / "episodes/001"
            pilot.mkdir(parents=True)
            (pilot / "scout.jpg").write_bytes(b"contact sheet")
            index = {"episode": 1, "video": video.name, "frames": [{"cell": "A", "seconds": 2.5}]}
            index_path = pilot / "scout.json"
            catalog_s4.write_json(index_path, index)
            catalog_s4.write_json(pilot / "qwen_scout.json", {"finish_reason": "length"})
            original = catalog_s4_review.legacy_scout(pilot, video, 1)
            recovered = root / catalog_s4.CATALOG / "episodes/001"
            recovered.mkdir(parents=True)
            # 无来源签名的旧图不能通过，即使原片同名。
            unsafe_result = {
                "source": catalog_s4.source_identity(video), "model": catalog_s4_review.QWEN,
                "image_sha256": original["image_sha256"], "index_sha256": original["index_sha256"],
                "candidates": [{"cell": "A", "seconds": 2.5}],
            }
            catalog_s4.write_json(recovered / "qwen_scout.json", unsafe_result)
            self.assertEqual(catalog_s4.status(root)[0]["qwen_status"], "截断")
            (recovered / "scout.jpg").write_bytes(b"contact sheet")
            catalog_s4.write_json(recovered / "scout.json", {
                **index, "source": catalog_s4.source_identity(video),
                "image_sha256": original["image_sha256"],
            })
            catalog_s4.write_json(recovered / "qwen_scout.json", {
                "source": catalog_s4.source_identity(video), "model": catalog_s4_review.QWEN,
                "image_sha256": original["image_sha256"], "index_sha256": original["index_sha256"],
                "candidates": [{"cell": "A", "seconds": 2.5}],
            })
            self.assertEqual(catalog_s4.status(root)[0]["qwen_status"], "待回看")
            (recovered / "qwen_scout.json").unlink()
            catalog_s4.write_json(recovered / "qwen_error.json", {
                **unsafe_result, "status": "粗查失败",
            })
            self.assertEqual(catalog_s4.status(root)[0]["qwen_status"], "粗查失败")
            index["frames"][0]["seconds"] = 3
            catalog_s4.write_json(index_path, index)
            self.assertEqual(catalog_s4.status(root)[0]["qwen_status"], "截断")

    def test_candidate_parser_accepts_markdown_checked_cell_ids(self):
        frames = [{"cell": "D", "seconds": 92.0}, {"cell": "J", "seconds": 121.0}]
        result = catalog_s4_review.parse_review({
            "finish_reason": "stop",
            "message": {"content": "| 格号 | 类别 | 观察 |\n| **D** | **地点** | 石桥 |\n- J｜器物｜金杯"},
        }, frames)
        self.assertEqual([(row["cell"], row["seconds"]) for row in result], [("D", 92.0), ("J", 121.0)])

    def test_empty_chunk_requires_explicit_no_candidate_marker(self):
        reply = {"finish_reason": "stop", "message": {"content": "无可用镜头"}}
        self.assertEqual(catalog_s4_review.parse_review(reply, [], allow_empty=True), [])
        reply["message"]["content"] = ""
        with self.assertRaisesRegex(ValueError, "未返回"):
            catalog_s4_review.parse_review(reply, [], allow_empty=True)

    def test_bad_single_row_retries_individual_cells_with_their_original_timecodes(self):
        from PIL import Image
        from tools.asset_pipeline.contact_sheet import FRAME_HEIGHT, FRAME_WIDTH, LABEL_HEIGHT

        frames = [{"cell": "Q", "seconds": 42.750}, {"cell": "R", "seconds": 43.250}]
        with tempfile.TemporaryDirectory() as folder:
            sheet = Path(folder) / "scout.jpg"
            with Image.new("RGB", (4 * FRAME_WIDTH, FRAME_HEIGHT + LABEL_HEIGHT)) as image:
                image.paste((245, 0, 0), (0, 0, FRAME_WIDTH, image.height))
                image.paste((0, 245, 0), (FRAME_WIDTH, 0, 2 * FRAME_WIDTH, image.height))
                image.save(sheet)

            def recognize(path, subset):
                if len(subset) != 1:
                    raise catalog_s4_review.ReviewFormatError("模型没有按格号回复")
                with Image.open(path) as cropped:
                    channel = 0 if subset[0]["cell"] == "Q" else 1
                    self.assertGreater(cropped.getpixel((50, 50))[channel], 230)
                reply = {"finish_reason": "stop", "message": {"content": "器物｜石碟"}}
                return catalog_s4_review.parse_review(reply, subset, allow_empty=True)

            found = catalog_s4_review.review_split_sheet(sheet, frames, recognize, rows_per_part=1)
            self.assertEqual([(row["cell"], row["seconds"]) for row in found],
                             [("Q", 42.750), ("R", 43.250)])

    def test_batch_review_budget_requests_a_shortlist_with_original_labels(self):
        frames = [{"cell": chr(65 + n), "seconds": n} for n in range(24)]
        prompt, budget = catalog_s4_review.review_prompt(frames, short=False)
        self.assertIn("最多 6 条", prompt)
        self.assertIn("A、B、C", prompt)
        self.assertIn("V、W、X", prompt)
        self.assertLessEqual(budget, 512)

    def test_candidate_contact_sheet_samples_the_spoken_window(self):
        hits = [
            {"term": "燕家堡", "start": 373.98, "end": 374.98},
            {"term": "燕家堡", "start": 375.0, "end": 376.0},
            {"term": "鬼灵门", "start": 706.2, "end": 707.6},
        ]
        self.assertEqual(catalog_s4_review.candidate_moments(hits, 1000), [374.48, 706.9])


@unittest.skipUnless(shutil.which("ffmpeg"), "需要 ffmpeg")
class EpisodeTranscriptTest(unittest.TestCase):
    def test_resume_keeps_valid_output_and_recovers_after_incomplete_output(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            video = root / "018 sample.mp4"
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=1",
                "-c:a", "aac", str(video),
            ], check=True)
            segments = [{"start": 0.0, "end": 0.6, "text": "示例台词"}]
            calls = []

            def recognize(audio, model):
                calls.append((audio.read_bytes()[:4], model))
                return {"segments": segments}

            def transcribe():
                return catalog_s4.transcribe_episode(root, 18, video, "test", recognize)

            self.assertTrue(transcribe())
            self.assertFalse(transcribe())
            transcript = root / "episodes/018/transcript.json"
            self.assertEqual(json.loads(transcript.read_text())["segments"], segments)
            audio = transcript.with_name("audio.wav")
            audio.write_bytes(b"RIFF")
            self.assertTrue(transcribe())
            self.assertGreater(audio.stat().st_size, 1000)
            self.assertEqual(len(calls), 1)
            transcript.write_text('{"segments": []}')
            self.assertTrue(transcribe())
            video.touch()
            self.assertTrue(transcribe())
            self.assertEqual(calls, [(b"RIFF", "test")] * 3)
