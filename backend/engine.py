import json
import logging
import math
import re
import subprocess
from fractions import Fraction
from pathlib import Path


class EditingError(Exception):
    pass


def positive_duration(value):
    try:
        duration = float(value)
    except (TypeError, ValueError):
        return None
    return duration if math.isfinite(duration) and duration > 0 else None


def probe(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe", "-f", "mov", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True, text=True,
    )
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


def run_ffmpeg(command, duration, on_progress, log_path):
    with log_path.open("w+", encoding="utf-8") as log:
        process = subprocess.Popen(
            ["ffmpeg", "-hide_banner", "-nostdin", "-progress", "pipe:1", "-nostats", *command],
            stdout=subprocess.PIPE, stderr=log, text=True,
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


def edit(paths, workdir, update):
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
                lambda progress: update("Analyzing clips", 30 * (elapsed + progress * duration) / original_duration),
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
        update("Analyzing clips", 30 * elapsed / original_duration)

    segments = [(index, start, end) for index, ranges in enumerate(plans) for start, end in ranges]
    if len(segments) > 500:
        raise EditingError("These clips contain too many separate pauses to process at once. Try fewer clips.")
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
        else:
            audio = f"anullsrc=r=48000:cl=stereo,atrim=duration={duration:.6f},asetpts=PTS-STARTPTS"
        filters.append(f"{audio}[a{number}]")
        inputs.append(f"[v{number}][a{number}]")
    filters.append(f"{''.join(inputs)}concat=n={len(segments)}:v=1:a=1[outv][outa]")
    graph = workdir / "filters.txt"
    graph.write_text(";\n".join(filters), encoding="utf-8")
    output = workdir / "edited.mp4"
    arguments = []
    for path in paths:
        arguments.extend(["-protocol_whitelist", "file,pipe", "-f", "mov", "-i", str(path)])
    edited_length = sum(end - start for _, start, end in segments)
    run_ffmpeg(
        ["-v", "error", *arguments, "-filter_complex_script", str(graph), "-map", "[outv]", "-map", "[outa]",
         "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-c:a", "aac", "-b:a", "192k",
         "-movflags", "+faststart", "-y", str(output)],
        edited_length, lambda progress: update("Creating your video", 30 + progress * 69), workdir / "encode.log",
    )
    return original_duration, probe(output)["container_duration"], warnings
