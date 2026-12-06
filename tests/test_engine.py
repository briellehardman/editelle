import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.captions import Word
from backend.engine import EditingError, edit, mistake_cuts, probe, render_captions, render_segments, retained_ranges


class SilenceRangesTest(unittest.TestCase):
    def test_padding_and_silent_clip(self):
        ranges = retained_ranges(8, [(1, 4), (6, 8)])
        self.assertAlmostEqual(ranges[0][1], 1.3)
        self.assertAlmostEqual(ranges[1][0], 3.7)
        self.assertAlmostEqual(ranges[1][1], 6.3)
        self.assertEqual(retained_ranges(5, [(0, 5)]), [(0.0, 5)])

    def test_smart_cuts_only_confident_separated_mistakes(self):
        words = [
            Word(0, .4, " Well"), Word(.6, .9, " uh,"), Word(1.1, 1.4, " we"),
            Word(1.6, 1.8, " uh?"), Word(2, 2.2, " huh"),
            Word(2.4, 2.6, " um", .2), Word(2.8, 3.1, " agree"),
        ]
        self.assertEqual(len(mistake_cuts(words, "en", 3.5)), 1)
        self.assertEqual(mistake_cuts(words, "es", 3.5), [])

    def test_restarts_are_detected_but_expressive_repetition_is_preserved(self):
        words = [
            Word(0, .3, " Well"), Word(.4, .55, " I"), Word(.6, .8, " thought—"),
            Word(1, 1.15, " I"), Word(1.2, 1.4, " thought"), Word(1.5, 1.8, " so."),
            Word(2, 2.2, " no"), Word(2.4, 2.6, " no"), Word(2.8, 3, " thanks."),
        ]
        cuts = mistake_cuts(words, "en", 3.5)
        self.assertEqual(len(cuts), 1)
        self.assertLess(cuts[0][0], words[1].start)
        self.assertGreater(cuts[0][1], words[2].end)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg and ffprobe required")
class EditingIntegrationTest(unittest.TestCase):
    def test_render_selected_source_segments_in_requested_order(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            sources = [directory / "red.mp4", directory / "blue.mp4"]
            for path, color in zip(sources, ("red", "blue")):
                subprocess.run([
                    "ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color={color}:s=160x90:r=25:d=3",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-y", str(path),
                ], check=True)
            infos = [probe(path) for path in sources]
            output = directory / "selected.mp4"
            render_segments(sources, infos, [(1, 1, 2), (0, 0, 1)], directory, output, lambda value: None)
            self.assertAlmostEqual(probe(output)["container_duration"], 2, delta=.1)
            for time, expected_channel in [(0.2, 2), (1.2, 0)]:
                frame = subprocess.check_output([
                    "ffmpeg", "-v", "error", "-ss", str(time), "-i", str(output),
                    "-frames:v", "1", "-vf", "scale=1:1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
                ])
                self.assertGreater(frame[expected_channel], frame[2 - expected_channel])

    def test_render_rejects_out_of_bounds_segments(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            source = directory / "source.mp4"
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=160x90:r=25:d=1",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-y", str(source),
            ], check=True)
            info = probe(source)
            for segments in ([], [(1, 0, .5)], [(0, -.1, .5)], [(0, 0, 2)], [(0, 0, float("nan"))]):
                with self.subTest(segments=segments), self.assertRaises(EditingError):
                    render_segments([source], [info], segments, directory, directory / "result.mp4", lambda value: None)

    def test_smart_edit_cuts_audio_and_retranscribes_for_captions(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            source = directory / "clip.mp4"
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=320x180:rate=30:duration=3",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-y", str(source),
            ], check=True)
            detected = [Word(0, .4, " hello"), Word(.7, 1, " uh"), Word(1.2, 1.6, " there")]
            final_words = [Word(0, .4, " hello"), Word(.82, 1.22, " there")]
            updates = []
            with patch("backend.engine.transcribe", side_effect=[(detected, "en"), (final_words, "en")]) as transcription:
                original, edited, _, words, cuts = edit([source], directory, lambda stage, value: updates.append(value), captions=True)
            self.assertEqual(len(cuts), 1)
            self.assertGreater(original - edited, .25)
            self.assertEqual(words, final_words)
            self.assertEqual(transcription.call_count, 2)
            self.assertTrue(all(a <= b for a, b in zip(updates, updates[1:])))
            self.assertTrue(probe(directory / "edited.mp4")["audio"])
            self.assertAlmostEqual(probe(directory / "edited.mp4")["fps"], 30, delta=.01)
            self.assertTrue((directory / "uncaptioned.mp4").exists())

    def test_source_chapters_do_not_extend_edited_duration(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            plain = directory / "plain.mp4"
            source = directory / "chapters.mp4"
            metadata = directory / "metadata.txt"
            metadata.write_text(";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=5000\ntitle=Test\n", encoding="utf-8")
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=160x90:rate=25:duration=2",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-y", str(plain),
            ], check=True)
            subprocess.run([
                "ffmpeg", "-v", "error", "-i", str(plain), "-f", "ffmetadata", "-i", str(metadata),
                "-map", "0", "-map_metadata", "1", "-c", "copy", "-y", str(source),
            ], check=True)
            _, edited, _, _, _ = edit([source], directory, lambda stage, value: None, smart_mistakes=False)
            self.assertAlmostEqual(edited, 2, delta=.1)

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
            original, edited, warnings, words, _ = edit([speaking, silent], directory, lambda stage, value: updates.append(value), smart_mistakes=False)
            self.assertEqual(words, [])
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
            original, edited, warnings, _, _ = edit([source], directory, lambda stage, value: None, smart_mistakes=False)
            self.assertAlmostEqual(edited, original, delta=0.1)
            self.assertIn("has no audio", " ".join(warnings))

    def test_captioned_video_without_speech_reports_it(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            source = directory / "no-speech.mp4"
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=160x90:rate=25:duration=2",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-y", str(source),
            ], check=True)
            with patch("backend.engine.transcribe", return_value=([], "en")):
                original, edited, warnings, words, _ = edit([source], directory, lambda stage, value: None, captions=True, smart_mistakes=False)
            self.assertEqual(words, [])
            self.assertAlmostEqual(edited, original, delta=0.1)
            self.assertIn("No speech was detected", " ".join(warnings))
            self.assertTrue((directory / "edited.mp4").exists())
            self.assertFalse((directory / "uncaptioned.mp4").exists())

    def test_captioned_export_contains_text_only_during_speech(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            source = directory / "clip.mp4"
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=black:size=320x180:rate=25:duration=3",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-y", str(source),
            ], check=True)
            with patch("backend.engine.transcribe", return_value=([Word(1, 2, " Hello")], "en")):
                _, _, _, words, _ = edit([source], directory, lambda stage, value: None, captions=True, caption_style="minimal", smart_mistakes=False)
            self.assertEqual(words, [Word(1, 2, " Hello")])

            def bright_pixels(at):
                result = subprocess.run([
                    "ffmpeg", "-v", "error", "-ss", str(at), "-i", str(directory / "edited.mp4"),
                    "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
                ], check=True, capture_output=True)
                return sum(value > 180 for value in result.stdout)

            self.assertGreater(bright_pixels(1.5), 50)
            self.assertLess(bright_pixels(0.5), 5)
            self.assertLess(bright_pixels(2.5), 5)
            self.assertFalse((directory / "captions.ass").exists())
            self.assertTrue((directory / "uncaptioned.mp4").exists())

            render_captions(directory, [Word(1, 2, " Corrected")], "highlighted", directory / "corrected.mp4", lambda value: None)
            self.assertTrue((directory / "corrected.mp4").exists())
            self.assertFalse((directory / "captions.ass").exists())
            self.assertEqual(probe(directory / "corrected.mp4")["container_duration"], probe(directory / "edited.mp4")["container_duration"])


if __name__ == "__main__":
    unittest.main()
