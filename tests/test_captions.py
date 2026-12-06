import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import HTTPException

from backend.app import CaptionCorrections, correct_captions, run_caption_job
from backend.captions import Word, transcribe, write_ass


class CaptionTest(unittest.TestCase):
    def test_transcription_uses_word_timestamps_and_keeps_zero_length_words(self):
        words = [
            SimpleNamespace(start=0.1, end=0.5, word=" Hello"),
            SimpleNamespace(start=0.5, end=0.5, word=" world"),
        ]
        segment = SimpleNamespace(start=0.1, end=0.5, text="Hello world", words=words)
        model = SimpleNamespace(transcribe=lambda *args, **kwargs: (iter([segment]), None))
        with patch("backend.captions.speech_model", return_value=model):
            result, _ = transcribe("video.mp4", 2, lambda stage, progress: None)
        self.assertEqual([word.text.strip() for word in result], ["Hello", "world"])
        self.assertGreater(result[1].end, result[1].start)

    def test_highlighting_follows_words_and_text_cannot_inject_ass_tags(self):
        words = [Word(0.1, 0.4, " Hello"), Word(0.4, 0.8, r" {\test}"), Word(2, 2.5, " again")]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "captions.ass"
            write_ass(path, words, 640, 360, "highlighted")
            text = path.read_text(encoding="utf-8")
        events = [line for line in text.splitlines() if line.startswith("Dialogue:")]
        self.assertEqual(len(events), 3)
        self.assertIn("0:00:00.10,0:00:00.40", events[0])
        self.assertIn("0:00:00.40,0:00:00.80", events[1])
        self.assertIn("0:00:02.00,0:00:02.50", events[2])
        self.assertNotIn(r"{\test}", text)
        self.assertIn("｛＼test｝", text)
        self.assertNotEqual(events[0].split(",,0,0,0,,")[1], events[1].split(",,0,0,0,,")[1])

    def test_corrections_preserve_word_timings_and_can_clear_a_word(self):
        job = {
            "status": "complete", "caption_style": "highlighted", "finished_at": 1,
            "words": [{"start": 0.1, "end": 0.4, "text": " Hello"}, {"start": 0.4, "end": 0.8, "text": " world"}],
        }
        with patch("backend.app.jobs", {"test": job}), patch("backend.app.executor") as executor:
            correct_captions("test", CaptionCorrections(texts=["Hi", ""]))
            args = executor.submit.call_args.args
            self.assertEqual(args[2], [Word(0.1, 0.4, " Hi"), Word(0.4, 0.8, " ")])
            self.assertEqual(job["status"], "queued")
            self.assertNotIn("finished_at", job)

    def test_invalid_corrections_and_failed_render_keep_existing_output(self):
        job = {"status": "complete", "caption_style": "minimal", "words": [{"start": 0, "end": 1, "text": " hello"}]}
        with patch("backend.app.jobs", {"test": job}), patch("backend.app.executor", Mock()):
            for texts in ([], [""], ["a" * 201], ["hello\nworld"]):
                with self.assertRaises(HTTPException):
                    correct_captions("test", CaptionCorrections(texts=texts))
            self.assertEqual(job["status"], "complete")

        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            (directory / "edited.mp4").write_bytes(b"previous")
            with patch("backend.app.jobs", {"test": job}), patch("backend.app.render_captions", side_effect=RuntimeError("test")), self.assertLogs(level="ERROR"):
                run_caption_job("test", [Word(0, 1, " corrected")], "minimal", directory)
            self.assertEqual((directory / "edited.mp4").read_bytes(), b"previous")
            self.assertEqual(job["status"], "complete")
            self.assertIn("Could not update captions", job["caption_error"])


if __name__ == "__main__":
    unittest.main()
