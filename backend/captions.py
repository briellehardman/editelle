import logging
import math
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


class CaptionError(Exception):
    pass


@dataclass(frozen=True)
class Word:
    start: float
    end: float
    text: str
    probability: float = 1.0


@lru_cache(maxsize=1)
def speech_model():
    from faster_whisper import WhisperModel
    from faster_whisper.utils import download_model
    from huggingface_hub.errors import LocalEntryNotFoundError

    try:
        model_path = download_model("small", local_files_only=True)
    except LocalEntryNotFoundError:
        model_path = None
    if not model_path or not all((Path(model_path) / name).is_file() for name in ("model.bin", "config.json", "tokenizer.json")):
        model_path = download_model("small")
    return WhisperModel(model_path, device="cpu", compute_type="int8", local_files_only=True)


def transcribe(video, duration, update, detect_mistakes=False):
    update("Loading speech model (first use may download it)", 65)
    try:
        model = speech_model()
    except Exception as error:
        logging.exception("Could not load the local speech model")
        raise CaptionError("Could not load the speech model. Check your internet connection for the first download and restart Editelle.") from error

    update("Transcribing speech", 65)
    words = []
    try:
        options = {"word_timestamps": True, "vad_filter": True, "beam_size": 5}
        if detect_mistakes:
            options["initial_prompt"] = "Um, uh, um, uh."
        segments, info = model.transcribe(str(video), **options)
        for segment in segments:
            if segment.text.strip() and not segment.words:
                raise CaptionError("Speech was detected, but word timestamps could not be generated.")
            for word in segment.words or []:
                if word.word.strip() and math.isfinite(word.start) and math.isfinite(word.end):
                    start = max(0.0, min(max(0.0, duration - 0.05), word.start))
                    end = min(duration, max(word.end, start + 0.05))
                    if end > start:
                        probability = getattr(word, "probability", 0.0)
                        words.append(Word(start, end, word.word, probability if math.isfinite(probability) else 0.0))
            update("Transcribing speech", 65 + min(1, max(0, segment.end / duration)) * 15)
    except CaptionError:
        raise
    except Exception as error:
        logging.exception("Local transcription failed")
        raise CaptionError("Could not transcribe this video locally. Check the terminal for details.") from error
    update("Transcribing speech", 80)
    return words, getattr(info, "language", None)


def ass_time(seconds):
    centiseconds = max(0, round(seconds * 100))
    hours, remainder = divmod(centiseconds, 360000)
    minutes, remainder = divmod(remainder, 6000)
    seconds, centiseconds = divmod(remainder, 100)
    return f"{hours}:{minutes:02d}:{seconds:02d}.{centiseconds:02d}"


def safe_text(text):
    return re.sub(r"\s+", " ", text).replace("\\", "＼").replace("{", "｛").replace("}", "｝")


def caption_groups(words, max_characters):
    groups = []
    group = []
    for word in words:
        length = len("".join(item.text for item in group) + word.text)
        if group and (len(group) >= 5 or length > max_characters or word.start - group[-1].end > 0.7):
            groups.append(group)
            group = []
        group.append(word)
        if re.search(r"[.!?。！？][\"'”’]?$", word.text.strip()):
            groups.append(group)
            group = []
    if group:
        groups.append(group)
    return groups


def write_ass(path, words, width, height, style):
    font_size = max(18, round(min(width, height) * (0.055 if style == "bold" else 0.05)))
    margin = max(12, round(height * 0.08))
    outline = max(1, round(font_size * (0.09 if style == "bold" else 0.07)))
    bold = -1 if style in {"bold", "highlighted"} else 0
    max_characters = max(12, min(42, int((width * 0.84) / (font_size * 0.6))))
    header = (
        "[Script Info]\nScriptType: v4.00+\n"
        f"PlayResX: {width}\nPlayResY: {height}\nWrapStyle: 0\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Caption,Arial,{font_size},&H00F8FBFC,&H00C4DAD2,&H002D3630,&H80000000,"
        f"{bold},0,0,0,100,100,0,0,1,{outline},1,2,{margin},{margin},{margin},1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    events = []
    for group in caption_groups(words, max_characters):
        pieces = [safe_text(word.text) for word in group]
        pieces[0] = pieces[0].lstrip()
        if style != "highlighted":
            events.append((group[0].start, group[-1].end, "".join(pieces)))
        else:
            for index, word in enumerate(group):
                end = group[index + 1].start if index + 1 < len(group) else word.end
                if end <= word.start:
                    continue
                line = "".join(
                    f"{{\\c&H7C9A8B&}}{piece}{{\\r}}" if part == index else piece
                    for part, piece in enumerate(pieces)
                )
                events.append((word.start, end, line))
    lines = [
        f"Dialogue: 0,{ass_time(start)},{ass_time(end)},Caption,,0,0,0,,{text}\n"
        for start, end, text in events if round(end * 100) > round(start * 100)
    ]
    path.write_text(header + "".join(lines), encoding="utf-8")
