import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.app import choose_sales_plan, create_sales_version, jobs, run_sales_job, run_sales_restore, sales_projects, undo_sales_video
from backend.captions import Word
from backend.engine import EditingError, probe
from backend.sales import Moment, analyze, distinct_plan, fit_duration, plan_video, render_video, split_range


class SalesPlanningTest(unittest.TestCase):
    def test_long_uninterrupted_speech_is_not_split_mid_word(self):
        words = [Word(index * .5, (index + 1) * .5, " word") for index in range(40)]
        self.assertEqual(split_range(0, 20, words), [(0, 20)])

    def test_silence_detection_does_not_remove_recognized_speech(self):
        info = {"duration": 10, "audio": True, "audio_duration": 10}
        word = Word(3.8, 4.2, " quiet")
        with tempfile.TemporaryDirectory() as temp, \
             patch("backend.sales.probe", return_value=info), \
             patch("backend.sales.transcribe", return_value=([word], "en")), \
             patch("backend.sales.detect_silence", return_value=[(2, 6)]), \
             patch("backend.sales.describe_frame", return_value="A product on a table"):
            _, moments, _ = analyze([Path(temp) / "clip.mp4"], Path(temp), lambda stage, progress: None)
        self.assertTrue(any(moment.start <= word.start and word.end <= moment.end for moment in moments))

    def test_speech_preservation_keeps_words_and_only_removes_confident_fillers(self):
        info = {"duration": 10, "audio": True, "audio_duration": 10}
        words = [
            Word(.1, .4, " Well"), Word(.6, .9, " um", .95), Word(1.1, 1.4, " we"),
            Word(2, 2.2, " I"), Word(2.4, 2.6, " I"), Word(2.8, 3.1, " think"),
            Word(5, 5.2, " quiet"), Word(8, 8.3, " done."),
        ]
        with tempfile.TemporaryDirectory() as temp, \
             patch("backend.sales.probe", return_value=info), \
             patch("backend.sales.transcribe", return_value=(words, "en")), \
             patch("backend.sales.detect_silence", return_value=[(4, 7)]), \
             patch("backend.sales.describe_frame") as vision:
            _, moments, _ = analyze([Path(temp) / "clip.mp4"], Path(temp), lambda stage, progress: None,
                                    preserve_speech=True)
        retained = [word.text.strip() for moment in moments for word in moment.words]
        self.assertEqual(retained, ["Well", "we", "I", "I", "think", "quiet", "done."])
        self.assertTrue(any(moment.start <= 4.85 and moment.end >= 5.35 for moment in moments))
        vision.assert_not_called()

    def test_speech_preservation_keeps_entire_clip_if_no_words_are_recognized(self):
        info = {"duration": 10, "audio": True, "audio_duration": 10}
        with tempfile.TemporaryDirectory() as temp, \
             patch("backend.sales.probe", return_value=info), \
             patch("backend.sales.transcribe", return_value=([], None)), \
             patch("backend.sales.detect_silence", return_value=[(2, 6)]):
            _, moments, warnings = analyze([Path(temp) / "clip.mp4"], Path(temp), lambda stage, progress: None,
                                           preserve_speech=True)
        self.assertEqual([(moment.start, moment.end) for moment in moments], [(0, 10)])
        self.assertIn("entire clip was kept", warnings[0])

    def test_preserving_speech_never_selects_or_reorders_moments_for_variations(self):
        job_id = "sales-test-preserve"
        moments = [Moment(0, 0, 8, "", []), Moment(0, 9, 20, "", [])]
        jobs[job_id] = {"status": "queued"}
        with tempfile.TemporaryDirectory() as temp:
            def version(project, number, plan, duration, update):
                return {"version": 1, "duration": 19, "plan": plan, "warnings": [], "words": []}
            try:
                with patch("backend.app.analyze", return_value=([{"duration": 20}], moments, [])), \
                     patch("backend.app.create_sales_version", side_effect=version), \
                     patch("backend.app.choose_sales_plan") as planner:
                    run_sales_job(job_id, [Path(temp) / "clip.mp4"], Path(temp), "tiktok", [10, 5], "",
                                  False, "minimal", True, "preserve")
                self.assertEqual(sales_projects[job_id]["outputs"][0]["versions"][0]["plan"]["moments"], [0, 1])
                self.assertEqual(len(jobs[job_id]["videos"]), 1)
                self.assertIn("Created one video", jobs[job_id]["warnings"][0])
                planner.assert_not_called()
            finally:
                jobs.pop(job_id, None)
                sales_projects.pop(job_id, None)

    def test_restoring_a_segment_preserves_corrections_and_undo(self):
        job_id = "sales-test-restore"
        words = [Word(.2, .8, " one"), Word(1.2, 1.8, " restored"), Word(2.2, 2.8, " three")]
        moments = [Moment(0, 0, 1, "", words[:1]), Moment(0, 2, 3, "", words[2:])]
        original = {"version": 1, "duration": 2, "plan": {"moments": [0, 1], "approach": "speech", "warnings": []},
                    "warnings": [], "words": [{"text": " corrected"}, {"text": " three"}]}
        project = {"outputs": [{"number": 1, "versions": [original], "current": 0}], "speech_mode": "preserve",
                   "moments": moments, "source_words": [words], "infos": [{"duration": 3}], "captions": True,
                   "durations": [None]}
        jobs[job_id] = {"status": "queued"}
        sales_projects[job_id] = project
        try:
            def version(project, number, plan, duration, update, corrections):
                self.assertEqual(corrections[(2, 0)], " corrected")
                self.assertEqual(corrections[(1, 0)], " three")
                self.assertEqual([word.text for word in project["moments"][2].words], [" one", " restored"])
                self.assertAlmostEqual(project["moments"][2].end, 1.85)
                return {"version": 2, "duration": 2.85, "plan": plan, "warnings": [], "words": []}
            with patch("backend.app.create_sales_version", side_effect=version):
                run_sales_restore(job_id, 1, 0, 0, 1.5)
            self.assertEqual(jobs[job_id]["videos"][0]["version"], 2)
            self.assertAlmostEqual(jobs[job_id]["videos"][0]["segments"][0]["end"], 1.85)
            self.assertTrue(jobs[job_id]["videos"][0]["can_undo"])
            self.assertEqual(undo_sales_video(job_id, 1)["videos"][0]["version"], 1)
        finally:
            jobs.pop(job_id, None)
            sales_projects.pop(job_id, None)

    def test_restoration_rejects_overlaps_without_changing_the_video(self):
        job_id = "sales-test-restore-overlap"
        moments = [Moment(0, 0, 1, "", []), Moment(0, 2, 3, "", [])]
        original = {"version": 1, "duration": 2, "plan": {"moments": [0, 1], "approach": "speech", "warnings": []},
                    "warnings": [], "words": []}
        project = {"outputs": [{"number": 1, "versions": [original], "current": 0}], "speech_mode": "preserve",
                   "moments": moments, "source_words": [[]], "infos": [{"duration": 3}], "captions": False}
        jobs[job_id] = {"status": "queued"}
        sales_projects[job_id] = project
        try:
            with self.assertLogs(level="ERROR"):
                run_sales_restore(job_id, 1, 0, 0, 2.5)
            self.assertIn("without overlapping", jobs[job_id]["operation_error"])
            self.assertEqual(len(project["moments"]), 2)
            self.assertEqual(project["outputs"][0]["current"], 0)
        finally:
            jobs.pop(job_id, None)
            sales_projects.pop(job_id, None)

    def test_rejects_invalid_or_unsupported_local_ai_plans(self):
        moments = [Moment(0, 0, 5, "product", [])]
        for result in (
            {"hook": 1, "moments": [], "approach": "product demonstration", "unsupported": []},
            {"hook": 0, "moments": [], "approach": "product demonstration", "unsupported": ["add music"]},
        ):
            with self.subTest(result=result), patch("backend.sales.local_chat", return_value=result):
                with self.assertRaises(EditingError):
                    plan_video(moments, "tiktok", 15, "add music", [])

    def test_repeated_model_moments_are_removed_and_reported(self):
        moments = [Moment(0, 0, 5, "product", [])]
        result = {"hook": 0, "moments": [0], "approach": "product demonstration", "unsupported": []}
        with patch("backend.sales.local_chat", return_value=result):
            plan = plan_video(moments, "tiktok", 15, "", [])
        self.assertEqual(plan["moments"], [0])
        self.assertIn("duplicate was removed", plan["warnings"][0])

    def test_planner_retries_invalid_ids_without_using_them(self):
        moments = [Moment(0, 0, 5, "product", [])]
        project = {"moments": moments, "platform": "tiktok"}
        invalid = {"hook": 4, "moments": [], "approach": "product demonstration", "unsupported": []}
        valid = {"hook": 0, "moments": [], "approach": "product demonstration", "unsupported": []}
        with patch("backend.sales.local_chat", side_effect=[invalid, valid]) as model:
            plan = choose_sales_plan(project, 5, "", [])
        self.assertEqual(model.call_count, 2)
        self.assertEqual(plan["moments"], [0])

    def test_batch_plans_need_a_distinct_hook_and_new_footage(self):
        moments = [Moment(0, index * 5, (index + 1) * 5, "product", []) for index in range(4)]
        previous = [{"moments": [0, 1], "approach": "product demonstration"}]
        self.assertFalse(distinct_plan({"moments": [0, 2]}, previous, moments))
        self.assertFalse(distinct_plan({"moments": [2, 0, 1]}, previous, moments))
        self.assertTrue(distinct_plan({"moments": [1, 0]}, previous, moments))
        self.assertTrue(distinct_plan({"moments": [2, 1]}, previous, moments))

    def test_requested_length_uses_whole_ranked_moments(self):
        moments = [Moment(0, 0, 6, "a", []), Moment(0, 6, 10, "b", []),
                   Moment(1, 0, 6, "c", []), Moment(1, 6, 10, "d", [])]
        plan = {"moments": [0, 1, 2, 3], "approach": "product demonstration"}
        selected = fit_duration(plan, 15, moments, [])
        length = sum(moments[index].end - moments[index].start for index in selected["moments"])
        self.assertEqual(length, 16)
        previous = [{"moments": [0, 1], "approach": "product demonstration"}]
        alternative = {"moments": [2, 1, 0, 3], "approach": "product demonstration"}
        selected = fit_duration(alternative, 15, moments, previous)
        self.assertTrue(distinct_plan(selected, previous, moments))

    def test_undo_follows_the_actual_version_parent_after_branching(self):
        job_id = "sales-test-undo"
        versions = [
            {"version": 1, "duration": 1, "plan": {"approach": "product demonstration"}, "warnings": [], "words": []},
            {"version": 2, "parent": 0, "duration": 1, "plan": {"approach": "authentic review"}, "warnings": [], "words": []},
            {"version": 3, "parent": 0, "duration": 1, "plan": {"approach": "aesthetic showcase"}, "warnings": [], "words": []},
        ]
        jobs[job_id] = {"status": "complete", "finished_at": time.time()}
        sales_projects[job_id] = {"outputs": [{"number": 1, "versions": versions, "current": 2}]}
        try:
            result = undo_sales_video(job_id, 1)
            self.assertEqual(result["videos"][0]["version"], 1)
            self.assertFalse(result["videos"][0]["can_undo"])
        finally:
            jobs.pop(job_id)
            sales_projects.pop(job_id)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg and ffprobe required")
class SalesRenderTest(unittest.TestCase):
    def test_version_render_does_not_replace_an_existing_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            source = directory / "source.mp4"
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=160x90:rate=25:duration=2",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-y", str(source),
            ], check=True)
            project = {
                "outputs": [], "directory": directory, "paths": [source], "infos": [probe(source)],
                "moments": [Moment(0, 0, 2, "product", [])], "captions": False, "caption_style": "minimal",
            }
            plan = {"moments": [0], "approach": "product demonstration", "warnings": []}
            result = create_sales_version(project, 1, plan, 1, lambda stage, progress: None)
            self.assertAlmostEqual(result["duration"], 2, delta=.1)
            self.assertIn("Requested 1 second;", result["warnings"][0])
            output = directory / "sales-1-v1" / "edited.mp4"
            self.assertTrue(output.exists())
            with self.assertRaises(EditingError):
                create_sales_version(project, 1, plan, 1, lambda stage, progress: None)
            self.assertTrue(output.exists())

    def test_selected_captions_follow_reordered_source_moments(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            source = directory / "source.mp4"
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=160x90:rate=25:duration=4",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-y", str(source),
            ], check=True)
            moments = [
                Moment(0, 0, 2, "first", [Word(.5, 1, " first")]),
                Moment(0, 2, 4, "second", [Word(2.5, 3, " second")]),
            ]
            workdir = directory / "output"
            workdir.mkdir()
            duration, words = render_video(
                [source], [probe(source)], moments, {"moments": [1, 0]}, workdir, True, "minimal",
                lambda stage, progress: None, {(1, 0): " corrected"},
            )
            self.assertAlmostEqual(duration, 4, delta=.15)
            self.assertEqual([word.text.strip() for word in words], ["corrected", "first"])
            self.assertAlmostEqual(words[0].start, .5)
            self.assertAlmostEqual(words[1].start, 2.5)
            self.assertTrue((workdir / "uncaptioned.mp4").exists())
            self.assertTrue((workdir / "edited.mp4").exists())


if __name__ == "__main__":
    unittest.main()
