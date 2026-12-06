import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from backend.app import jobs, run_job
from backend.planner import PlanningError, interpret, validate_plan


class PlanningTest(unittest.TestCase):
    def test_validate_rejects_unsupported_and_invalid_plans(self):
        plan = {
            "order": "reverse", "captions": "unchanged", "caption_style": "bold",
            "smart_mistakes": "unchanged", "unsupported": [],
        }
        self.assertEqual(validate_plan(plan), plan)
        with self.assertRaisesRegex(PlanningError, "not supported"):
            validate_plan({**plan, "unsupported": ["choose the strongest reaction"]})
        with self.assertRaisesRegex(PlanningError, "invalid"):
            validate_plan({**plan, "order": "delete"})
        with self.assertRaisesRegex(PlanningError, "invalid"):
            validate_plan({**plan, "extra": "not allowed"})

    def test_missing_local_model_is_reported(self):
        with patch("urllib.request.OpenerDirector.open", side_effect=URLError("connection refused")):
            with self.assertRaisesRegex(PlanningError, "Local AI is unavailable"):
                interpret("Reverse the clips")

    def test_downloading_model_is_reported(self):
        error = HTTPError("http://127.0.0.1:11434/api/chat", 404, "Not Found", {}, None)
        with patch("urllib.request.OpenerDirector.open", side_effect=error):
            with self.assertRaisesRegex(PlanningError, "not ready"):
                interpret("Reverse the clips")

    def test_empty_instructions_are_rejected(self):
        with self.assertRaisesRegex(PlanningError, "Enter editing instructions"):
            interpret(" ")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg and ffprobe required")
    def test_confirmed_plan_reverses_real_video_output(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            paths = [directory / "red.mp4", directory / "blue.mp4"]
            for path, color in zip(paths, ("red", "blue")):
                subprocess.run([
                    "ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color={color}:s=160x90:r=25:d=1",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-y", str(path),
                ], check=True)
            plan = {
                "order": "reverse", "captions": "unchanged", "caption_style": "unchanged",
                "smart_mistakes": "unchanged", "unsupported": [],
            }
            jobs["plan-test"] = {"status": "queued"}
            try:
                run_job("plan-test", paths, directory, False, "minimal", False, plan)
                self.assertEqual(jobs["plan-test"]["status"], "complete")
                self.assertEqual(jobs["plan-test"]["applied_instructions"], ["Clips reversed"])
                frame = subprocess.check_output([
                    "ffmpeg", "-v", "error", "-i", str(directory / "edited.mp4"),
                    "-frames:v", "1", "-vf", "scale=1:1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
                ])
                self.assertGreater(frame[2], frame[0])
            finally:
                jobs.pop("plan-test")


if __name__ == "__main__":
    unittest.main()
