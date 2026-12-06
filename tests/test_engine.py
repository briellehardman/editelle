import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from backend.engine import edit, probe, retained_ranges


class SilenceRangesTest(unittest.TestCase):
    def test_padding_and_silent_clip(self):
        ranges = retained_ranges(8, [(1, 4), (6, 8)])
        self.assertAlmostEqual(ranges[0][1], 1.3)
        self.assertAlmostEqual(ranges[1][0], 3.7)
        self.assertAlmostEqual(ranges[1][1], 6.3)
        self.assertEqual(retained_ranges(5, [(0, 5)]), [(0.0, 5)])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg and ffprobe required")
class EditingIntegrationTest(unittest.TestCase):
    def test_edit_combines_and_trims_without_discarding_silent_footage(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            speaking = directory / "speaking.mp4"
            silent = directory / "silent.mov"
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=25:duration=5",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=5",
                "-af", "volume=volume='if(between(t,1,3.5),0,0.5)':eval=frame",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-y", str(speaking),
            ], check=True)
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=180x320:rate=25:duration=2",
                "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                "-filter:a", "atrim=duration=1.96", "-t", "2", "-c:v", "libx264",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-y", str(silent),
            ], check=True)
            updates = []
            original, edited, warnings = edit([speaking, silent], directory, lambda stage, value: updates.append(value))
            self.assertAlmostEqual(original, 7, delta=0.15)
            self.assertAlmostEqual(edited, 5.1, delta=0.25)
            self.assertIn("kept intact", " ".join(warnings))
            self.assertTrue(all(a <= b for a, b in zip(updates, updates[1:])))
            output = probe(directory / "edited.mp4")
            self.assertEqual((output["width"], output["height"]), (320, 180))
            self.assertTrue(output["audio"])
            self.assertAlmostEqual(output["container_duration"], edited, delta=0.01)

    def test_video_without_audio_is_preserved(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            source = directory / "no-audio.mp4"
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=160x90:rate=25:duration=2",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-y", str(source),
            ], check=True)
            original, edited, warnings = edit([source], directory, lambda stage, value: None)
            self.assertAlmostEqual(edited, original, delta=0.1)
            self.assertIn("has no audio", " ".join(warnings))


if __name__ == "__main__":
    unittest.main()
