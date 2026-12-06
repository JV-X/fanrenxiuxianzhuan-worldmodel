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
