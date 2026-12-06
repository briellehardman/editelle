import json
import logging
import math
import re
import subprocess
from fractions import Fraction
from pathlib import Path

from backend.captions import CaptionError, transcribe, write_ass


class EditingError(Exception):
    pass


def positive_duration(value):
    try:
        duration = float(value)
    except (TypeError, ValueError):
        return None
    return duration if math.isfinite(duration) and duration > 0 else None


def probe(path):
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe", "-f", "mov", "-show_streams", "-show_format", "-of", "json", str(path)],
            capture_output=True, text=True, timeout=60,
        )
    except subprocess.TimeoutExpired as error:
        raise EditingError("Reading this clip took too long. Check that the file is playable.") from error
    if result.returncode:
        raise EditingError("A clip could not be read. Please use a valid MP4 or MOV file.")
    data = json.loads(result.stdout)
    video = next((stream for stream in data["streams"] if stream["codec_type"] == "video" and not stream.get("disposition", {}).get("attached_pic")), None)
    if not video:
        raise EditingError("A clip does not contain a video track.")
    container_duration = positive_duration(data["format"].get("duration"))
    duration = positive_duration(video.get("duration")) or container_duration
    if not duration:
        raise EditingError("A clip has an invalid duration.")
    rotation = next((side.get("rotation", 0) for side in video.get("side_data_list", []) if "rotation" in side), video.get("tags", {}).get("rotate", 0))
    width, height = video["width"], video["height"]
    if abs(int(rotation)) % 180 == 90:
        width, height = height, width
    try:
        fps = float(Fraction(video.get("avg_frame_rate", "30/1")))
    except (ValueError, ZeroDivisionError):
        fps = 30
    if not math.isfinite(fps) or fps <= 0:
        fps = 30
    audio = next((stream for stream in data["streams"] if stream["codec_type"] == "audio"), None)
    return {
        "duration": duration,
        "container_duration": container_duration or duration,
        "width": width,
        "height": height,
        "fps": min(fps, 60),
        "audio": audio is not None,
        "audio_duration": (positive_duration(audio.get("duration")) or duration) if audio else 0,
    }


def retained_ranges(duration, silence):
    """Keep 300 ms of room around speech and leave fully silent clips intact."""
    cursor = 0.0
    ranges = []
    for start, end in silence:
        cut_start = 0 if start <= 0.01 else start + 0.3
        cut_end = duration if end >= duration - 0.05 else end - 0.3
        cut_start = max(cursor, min(duration, cut_start))
        cut_end = max(cut_start, min(duration, cut_end))
        if cut_end <= cut_start:
            continue
        if cut_start > cursor:
            ranges.append((cursor, cut_start))
        cursor = cut_end
    if cursor < duration:
        ranges.append((cursor, duration))
    ranges = [(start, end) for start, end in ranges if end - start >= 0.05]
    return ranges or [(0.0, duration)]


def run_ffmpeg(command, duration, on_progress, log_path, cwd=None):
    with log_path.open("w+", encoding="utf-8") as log:
        process = subprocess.Popen(
            ["ffmpeg", "-hide_banner", "-nostdin", "-progress", "pipe:1", "-nostats", *command],
            stdout=subprocess.PIPE, stderr=log, text=True, cwd=cwd,
        )
        for line in process.stdout:
            if line.startswith("out_time_us="):
                try:
                    on_progress(min(1.0, max(0.0, int(line.split("=", 1)[1]) / 1_000_000 / duration)))
                except ValueError:
                    pass
        process.stdout.close()
        code = process.wait()
        log.seek(0)
        output = log.read()
    if code:
        logging.error("FFmpeg failed: %s", output[-4000:])
        raise EditingError("FFmpeg could not process a clip. Check its codec and that FFmpeg includes libx264, then try again.")
    return output


def detect_silence(path, duration, on_progress, log_path):
    output = run_ffmpeg(
        ["-v", "info", "-protocol_whitelist", "file,pipe", "-f", "mov", "-i", str(path),
         "-vn", "-af", "silencedetect=noise=-40dB:d=1.2", "-f", "null", "-"],
        duration, on_progress, log_path,
    )
    events = re.findall(r"silence_(start|end):\s*(-?\d+(?:\.\d+)?)", output)
    silence = []
    start = None
    for kind, value in events:
        if kind == "start":
            start = max(0.0, float(value))
        elif start is not None:
            silence.append((start, min(duration, float(value))))
            start = None
    if start is not None:
        silence.append((start, duration))
    return silence


def render_captions(workdir, words, style, output, update):
    source = workdir / "uncaptioned.mp4"
    info = probe(source)
    subtitle_file = workdir / "captions.ass"
    try:
        write_ass(subtitle_file, [word for word in words if word.text.strip()], info["width"], info["height"], style)
        try:
            run_ffmpeg(
                ["-v", "error", "-i", str(source), "-vf", "ass=captions.ass",
                 "-map_chapters", "-1",
                 "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-c:a", "copy",
                 "-movflags", "+faststart", "-y", str(output)],
                info["container_duration"], update, workdir / "captions.log", cwd=workdir,
            )
        except EditingError as error:
            raise EditingError("Could not add captions. Make sure FFmpeg includes the libass subtitle filter.") from error
    finally:
        subtitle_file.unlink(missing_ok=True)


def mistake_cuts(words, language, duration):
    if language != "en":
        return []
    cuts = []
    repeated_starters = {"i", "we", "you", "he", "she", "it", "they", "the", "a", "to"}

    def normalized(word):
        return re.sub(r"^[^\w]+|[^\w]+$", "", word.text, flags=re.UNICODE).casefold()

    for index in range(1, len(words) - 1):
        previous, word, following = words[index - 1:index + 2]
        text, next_text = normalized(word), normalized(following)
        if index + 3 < len(words):
            second, restart, restarted_second = words[index + 1:index + 4]
            restarted_phrase = (
                text in {"i", "we"}
                and second.text.rstrip().endswith(("-", "—", "–"))
                and normalized(restart) == text
                and normalized(second) == normalized(restarted_second)
                and all(part.probability >= 0.7 for part in (word, second, restart, restarted_second))
                and second.end - word.start <= 0.9
                and 0 <= restart.start - second.end <= 0.5
                and word.start - previous.end >= 0.06
                and restart.start - second.end >= 0.08
            )
            if restarted_phrase:
                start = max(previous.end + 0.06, word.start - 0.04)
                end = min(restart.start - 0.08, second.end + 0.04)
                if start >= 0.15 and duration - end >= 0.15 and end - start >= 0.08 and (not cuts or start - cuts[-1][1] >= 0.15):
                    cuts.append((start, end))
                continue
        if word.probability < 0.7 or following.probability < 0.7 or not 0.10 <= word.end - word.start <= 0.9:
            continue
        if any(mark in word.text for mark in ("?", "!", "？", "！")):
            continue
        filler = text in {"um", "uh"} and next_text not in {"huh", "hmm", "hum"}
        repetition = text in repeated_starters and text == next_text and following.start - word.end <= 0.4
        fragment = word.text.rstrip().endswith(("-", "—", "–")) and len(text) >= 2 and len(next_text) > len(text) and next_text.startswith(text)
        if not (filler or repetition or fragment):
            continue
        if word.start - previous.end < 0.06 or following.start - word.end < 0.08:
            continue
        if filler and (word.start - previous.end > 1.5 or following.start - word.end > 1.0):
            continue
        start = max(previous.end + 0.06, word.start - 0.04)
        end = min(following.start - 0.08, word.end + 0.04)
        if start >= 0.15 and duration - end >= 0.15 and end - start >= 0.08 and (not cuts or start - cuts[-1][1] >= 0.15):
            cuts.append((start, end))
    return cuts


def remove_mistakes(source, output, cuts, duration, workdir, update):
    ranges = []
    cursor = 0.0
    for start, end in cuts:
        ranges.append((cursor, start))
        cursor = end
    if duration - cursor < 0.15:
        raise EditingError("The detected edit is too close to the end of the video. Try disabling smart mistake removal.")
    ranges.append((cursor, duration))
    if len(ranges) > 500:
        raise EditingError("Too many speech edits were detected. Try fewer clips.")
    filters = []
    inputs = []
    for index, (start, end) in enumerate(ranges):
        length = end - start
        filters.append(f"[0:v:0]trim=start={start:.6f}:end={end:.6f},setpts=PTS-STARTPTS[v{index}]")
        filters.append(
            f"[0:a:0]atrim=start={start:.6f}:end={end:.6f},asetpts=PTS-STARTPTS,"
            f"afade=t=in:st=0:d=0.015,afade=t=out:st={length - 0.015:.6f}:d=0.015[a{index}]"
        )
        inputs.append(f"[v{index}][a{index}]")
    filters.append(f"{''.join(inputs)}concat=n={len(ranges)}:v=1:a=1[outv][outa]")
    graph = workdir / "mistake-filters.txt"
    graph.write_text(";\n".join(filters), encoding="utf-8")
    run_ffmpeg(
        ["-v", "error", "-i", str(source), "-filter_complex_script", str(graph), "-map", "[outv]", "-map", "[outa]",
         "-map_chapters", "-1",
         "-r", f"{probe(source)['fps']:.6f}", "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-c:a", "aac", "-b:a", "192k",
         "-movflags", "+faststart", "-y", str(output)],
        sum(end - start for start, end in ranges), update, workdir / "mistakes.log",
    )


def render_segments(paths, infos, segments, workdir, output, update, smooth_audio=False):
    if not segments or len(segments) > 500:
        raise EditingError("The edit must contain between 1 and 500 video segments.")
    if len(paths) != len(infos) or not infos:
        raise EditingError("The edit has an invalid source list.")
    for index, start, end in segments:
        if (
            not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(paths)
            or not isinstance(start, (int, float)) or not isinstance(end, (int, float))
            or not math.isfinite(start) or not math.isfinite(end)
            or start < 0 or end > infos[index]["duration"] or end - start < 0.05
        ):
            raise EditingError("The edit contains an invalid video segment.")
    target_width = max(2, infos[0]["width"] // 2 * 2)
    target_height = max(2, infos[0]["height"] // 2 * 2)
    fps = infos[0]["fps"]
    filters = []
    inputs = []
    for number, (index, start, end) in enumerate(segments):
        duration = end - start
        filters.append(
            f"[{index}:v:0]trim=start={start:.6f}:end={end:.6f},setpts=PTS-STARTPTS,"
            f"scale={target_width}:{target_height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
            f"pad={target_width}:{target_height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps:.6f},format=yuv420p[v{number}]"
        )
        if infos[index]["audio"]:
            audio = f"[{index}:a:0]atrim=start={start:.6f}:end={end:.6f},asetpts=PTS-STARTPTS,aresample=48000,aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,apad,atrim=duration={duration:.6f}"
            if smooth_audio:
                audio += f",afade=t=in:st=0:d=0.015,afade=t=out:st={duration - 0.015:.6f}:d=0.015"
        else:
            audio = f"anullsrc=r=48000:cl=stereo,atrim=duration={duration:.6f},asetpts=PTS-STARTPTS"
        filters.append(f"{audio}[a{number}]")
        inputs.append(f"[v{number}][a{number}]")
    filters.append(f"{''.join(inputs)}concat=n={len(segments)}:v=1:a=1[outv][outa]")
    graph = workdir / "filters.txt"
    graph.write_text(";\n".join(filters), encoding="utf-8")
    arguments = []
    for path in paths:
        arguments.extend(["-protocol_whitelist", "file,pipe", "-f", "mov", "-i", str(path)])
    edited_length = sum(end - start for _, start, end in segments)
    run_ffmpeg(
        ["-v", "error", *arguments, "-filter_complex_script", str(graph), "-map", "[outv]", "-map", "[outa]",
         "-map_chapters", "-1",
         "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-c:a", "aac", "-b:a", "192k",
         "-movflags", "+faststart", "-y", str(output)],
        edited_length,
        update,
        workdir / "encode.log",
    )


def edit(paths, workdir, update, captions=False, caption_style="minimal", smart_mistakes=True):
    if caption_style not in {"minimal", "bold", "highlighted"}:
        raise EditingError("Please choose a valid caption style.")
    analysis_limit = 15 if smart_mistakes else (20 if captions else 30)
    update("Analyzing clips", 0)
    infos = [probe(path) for path in paths]
    original_duration = sum(info["duration"] for info in infos)
    plans = []
    warnings = []
    elapsed = 0.0
    for index, (path, info) in enumerate(zip(paths, infos)):
        duration = info["duration"]
        if info["audio"]:
            silence = detect_silence(
                path, duration,
                lambda progress: update("Analyzing clips", analysis_limit * (elapsed + progress * duration) / original_duration),
                workdir / f"analysis-{index}.log",
            )
            fully_silent = (
                len(silence) == 1 and silence[0][0] <= 0.05
                and silence[0][1] >= min(duration, info["audio_duration"]) - 0.05
            )
            ranges = [(0.0, duration)] if fully_silent else retained_ranges(duration, silence)
            if fully_silent:
                warnings.append(f"Clip {index + 1} was kept intact because no audible content was detected.")
        else:
            ranges = [(0.0, duration)]
            warnings.append(f"Clip {index + 1} has no audio and was kept intact.")
        plans.append(ranges)
        elapsed += duration
        update("Analyzing clips", analysis_limit * elapsed / original_duration)

    segments = [(index, start, end) for index, ranges in enumerate(plans) for start, end in ranges]
    if len(segments) > 500:
        raise EditingError("These clips contain too many separate pauses to process at once. Try fewer clips.")
    output = workdir / "edited.mp4"
    initial_output = workdir / "pre-smart.mp4" if smart_mistakes else (workdir / "uncaptioned.mp4" if captions else output)
    render_segments(
        paths, infos, segments, workdir, initial_output,
        lambda progress: update("Creating your video", analysis_limit + progress * ((45 - analysis_limit) if smart_mistakes else (45 if captions else 69))),
    )
    cuts = []
    if smart_mistakes:
        try:
            duration = probe(initial_output)["container_duration"]
            detected, language = transcribe(
                initial_output, duration,
                lambda stage, progress: update("Finding speech mistakes", 45 + (progress - 65)),
                detect_mistakes=True,
            )
            cuts = mistake_cuts(detected, language, duration)
            target = workdir / "uncaptioned.mp4" if captions else output
            if cuts:
                remove_mistakes(initial_output, target, cuts, duration, workdir, lambda progress: update("Removing speech mistakes", 60 + progress * 15))
            else:
                initial_output.replace(target)
                update("No confident speech mistakes found", 75)
            if language and language != "en":
                warnings.append("Smart mistake removal currently supports English speech only; the speech was kept.")
            initial_output = target
        except CaptionError as error:
            raise EditingError(str(error)) from error
        finally:
            (workdir / "pre-smart.mp4").unlink(missing_ok=True)
    words = []
    if captions:
        keep_source = False
        try:
            duration = probe(initial_output)["container_duration"]
            words, _ = transcribe(
                initial_output, duration,
                (lambda stage, progress: update(stage, 75 + (progress - 65))) if smart_mistakes else update,
            )
            if words:
                render_captions(workdir, words, caption_style, output, lambda progress: update("Adding captions", (90 + progress * 9) if smart_mistakes else (80 + progress * 19)))
                keep_source = True
            else:
                warnings.append("No speech was detected, so this video has no captions.")
                initial_output.replace(output)
        except CaptionError as error:
            raise EditingError(str(error)) from error
        finally:
            if not keep_source:
                initial_output.unlink(missing_ok=True)
    return original_duration, probe(output)["container_duration"], warnings, words, cuts
