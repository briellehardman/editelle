import asyncio
import json
import logging
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, suppress
from dataclasses import asdict
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StrictStr
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.background import BackgroundTask

from backend.captions import Word
from backend.engine import EditingError, edit, probe, render_captions
from backend.planner import PlanningError, interpret, validate_plan
from backend.sales import PLATFORMS, InvalidSalesPlan, Moment, analyze, fit_duration, plan_video, render_video

ROOT = Path(__file__).resolve().parent.parent
ORIGINS = {"https://briellehardman.github.io", "http://localhost:8000", "http://127.0.0.1:8000"}
TAILSCALE_HOST = os.environ.get("EDITELLE_TAILSCALE_HOST", "").lower().rstrip(".")
if TAILSCALE_HOST:
    if not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+\.ts\.net", TAILSCALE_HOST):
        raise RuntimeError("EDITELLE_TAILSCALE_HOST must be this device's Tailscale .ts.net hostname.")
    ORIGINS.add(f"https://{TAILSCALE_HOST}")
MAX_UPLOAD = 2 * 1024 * 1024 * 1024
MAX_CAPTION_BODY = 2 * 1024 * 1024
MAX_CLIPS = 20
JOB_TTL = 60 * 60
jobs = {}
sales_projects = {}
uploads = {}
lock = threading.Lock()
executor = ThreadPoolExecutor(max_workers=1)
storage = tempfile.TemporaryDirectory(prefix="editelle-")


def remove_expired():
    now = time.time()
    with lock:
        expired = [key for key, job in jobs.items() if job.get("finished_at") and now - job["finished_at"] > JOB_TTL]
        for key in expired:
            del jobs[key]
            sales_projects.pop(key, None)
        expired_uploads = [key for key, upload in uploads.items()
                           if not upload["active"] and now - upload["updated"] > JOB_TTL]
        for key in expired_uploads:
            del uploads[key]
    for key in expired:
        shutil.rmtree(Path(storage.name) / key, ignore_errors=False)
    for key in expired_uploads:
        shutil.rmtree(Path(storage.name) / f"upload-{key}", ignore_errors=False)


async def cleanup_loop():
    while True:
        await asyncio.sleep(300)
        remove_expired()


@asynccontextmanager
async def lifespan(app):
    task = asyncio.create_task(cleanup_loop())
    yield
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task
    executor.shutdown(wait=True)
    storage.cleanup()


app = FastAPI(lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", *([TAILSCALE_HOST] if TAILSCALE_HOST else [])])
app.add_middleware(
    CORSMiddleware, allow_origins=list(ORIGINS), allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type"],
)


@app.middleware("http")
async def protect_api(request: Request, call_next):
    if request.url.path.startswith("/api/"):
        origin = request.headers.get("origin")
        if origin and origin not in ORIGINS:
            return JSONResponse({"detail": "This origin is not allowed to use the local engine."}, status_code=403)
        if request.method == "POST":
            try:
                size = int(request.headers.get("content-length", ""))
            except ValueError:
                return JSONResponse({"detail": "A valid upload size is required."}, status_code=411)
            if request.url.path.endswith("/captions") and size > MAX_CAPTION_BODY:
                return JSONResponse({"detail": "The caption corrections are too large."}, status_code=413)
            if (request.url.path == "/api/plan" or request.url.path.endswith(("/revise", "/restore"))) and size > 16000:
                return JSONResponse({"detail": "The editing instructions are too large."}, status_code=413)
            if size > MAX_UPLOAD or size < 0:
                return JSONResponse({"detail": "The combined upload must be under 2 GB."}, status_code=413)
    response = await call_next(request)
    if request.headers.get("access-control-request-private-network") == "true" and request.headers.get("origin") in ORIGINS:
        response.headers["Access-Control-Allow-Private-Network"] = "true"
    return response


def run_job(job_id, paths, directory, captions, caption_style, smart_mistakes, plan):
    def update(stage, progress):
        with lock:
            jobs[job_id].update(stage=stage, progress=round(min(99, max(0, progress)), 1), status="processing")

    try:
        changes = []
        if plan is not None:
            if plan["order"] == "reverse":
                if len(paths) < 2:
                    raise PlanningError("At least two clips are needed to reverse their order.")
                paths = list(reversed(paths))
                changes.append("Clips reversed")
            if plan["captions"] != "unchanged":
                captions = plan["captions"] == "on"
                changes.append(f"Captions {plan['captions']}")
            if plan["caption_style"] != "unchanged":
                if not captions:
                    raise PlanningError("Turn captions on to use a caption style.")
                caption_style = plan["caption_style"]
                changes.append(f"{caption_style.title()} caption style")
            if plan["smart_mistakes"] != "unchanged":
                smart_mistakes = plan["smart_mistakes"] == "on"
                changes.append(f"Smart mistake removal {plan['smart_mistakes']}")
            if not changes:
                raise PlanningError("No supported edit was identified. Try a more specific instruction.")
        original, edited, warnings, words, cuts = edit(
            paths, directory, update, captions=captions, caption_style=caption_style, smart_mistakes=smart_mistakes,
        )
        with lock:
            jobs[job_id].update(
                status="complete", stage="Your video is ready", progress=100,
                original_duration=original, edited_duration=edited, warnings=warnings,
                words=[asdict(word) for word in words], caption_style=caption_style,
                caption_revision=0, mistakes_removed=len(cuts), smart_mistakes_used=smart_mistakes,
                applied_instructions=changes, finished_at=time.time(),
            )
    except (EditingError, PlanningError) as error:
        logging.warning("Video processing failed: %s", error)
        with lock:
            jobs[job_id].update(status="failed", error=str(error), finished_at=time.time())
    except Exception:
        logging.exception("Unexpected video processing error")
        with lock:
            jobs[job_id].update(status="failed", error="The editing engine encountered an unexpected error. Check the local terminal.", finished_at=time.time())
    finally:
        for path in paths:
            path.unlink(missing_ok=True)


def run_caption_job(job_id, words, style, directory):
    output = directory / "corrected.mp4"

    def update(progress):
        with lock:
            jobs[job_id].update(stage="Updating captions", progress=round(progress * 99, 1))

    try:
        render_captions(directory, words, style, output, update)
        output.replace(directory / "edited.mp4")
        with lock:
            job = jobs[job_id]
            job.update(
                status="complete", stage="Your captions are ready", progress=100,
                words=[asdict(word) for word in words], caption_revision=job["caption_revision"] + 1,
                caption_error=None, finished_at=time.time(),
            )
    except Exception as error:
        logging.exception("Caption update failed")
        message = str(error) if isinstance(error, EditingError) else "Could not update captions. Check the local terminal."
        with lock:
            jobs[job_id].update(status="complete", stage="Caption update failed", caption_error=message, finished_at=time.time())
    finally:
        output.unlink(missing_ok=True)


class CaptionCorrections(BaseModel):
    texts: list[StrictStr]


class EditingInstructions(BaseModel):
    instructions: StrictStr


class SalesRevision(BaseModel):
    instructions: StrictStr = ""
    regenerate: bool = False


class SalesRestore(BaseModel):
    segment: int
    start: float
    end: float


def sales_result(project):
    results = []
    for output in project["outputs"]:
        version = output["versions"][output["current"]]
        result = {
            "number": output["number"], "version": version["version"], "duration": version["duration"],
            "approach": version["plan"]["approach"], "warnings": version["warnings"],
            "can_undo": version.get("parent") is not None,
            "words": version["words"],
        }
        if project.get("speech_mode") == "preserve":
            selected = [project["moments"][index] for index in version["plan"]["moments"]]
            result["segments"] = []
            for moment in selected:
                others = [item for item in selected if item is not moment and item.clip == moment.clip]
                result["segments"].append({
                    "clip": moment.clip + 1, "start": moment.start, "end": moment.end,
                    "min_start": max((item.end for item in others if item.end <= moment.start), default=0),
                    "max_end": min((item.start for item in others if item.start >= moment.end),
                                   default=project["infos"][moment.clip]["duration"]),
                })
        results.append(result)
    return results


def duration_tolerance(duration):
    return max(.25, min(2, duration * .1))


def choose_sales_plan(project, duration, instructions, previous, exclude=None):
    best = None
    invalid = None
    received_valid = False
    for attempt in range(3):
        try:
            plan = plan_video(project["moments"], project["platform"], duration, instructions, previous, attempt)
        except InvalidSalesPlan as error:
            invalid = error
            continue
        received_valid = True
        if plan is None:
            return None
        plan = fit_duration(plan, duration, project["moments"], previous)
        if not plan or (exclude and plan["moments"] == exclude["moments"]):
            continue
        length = sum(project["moments"][index].end - project["moments"][index].start for index in plan["moments"])
        difference = abs(length - duration) if duration else 0
        if best is None or difference < best[0]:
            best = (difference, plan)
        if not duration or difference <= duration_tolerance(duration):
            break
    if not received_valid and invalid:
        raise invalid
    return best[1] if best else None


def create_sales_version(project, number, plan, duration, update, corrections=None):
    output = next((item for item in project["outputs"] if item["number"] == number), None)
    version_number = len(output["versions"]) + 1 if output else 1
    directory = project["directory"] / f"sales-{number}-v{version_number}"
    try:
        directory.mkdir()
    except FileExistsError as error:
        raise EditingError("The destination for this version already exists. Restart the project.") from error
    try:
        edited, words = render_video(
            project["paths"], project["infos"], project["moments"], plan, directory,
            project["captions"], project["caption_style"], update, corrections,
        )
    except Exception:
        if directory.exists():
            shutil.rmtree(directory)
        raise
    warnings = list(plan["warnings"])
    if duration and abs(edited - duration) > duration_tolerance(duration):
        unit = "second" if duration == 1 else "seconds"
        if project.get("speech_mode") == "preserve":
            warnings.append(f"Requested {duration:g} {unit}; keeping the speech produced {edited:.1f} seconds.")
        else:
            warnings.append(f"Requested {duration:g} {unit}; the available complete moments produced {edited:.1f} seconds.")
    if project["captions"] and not words:
        warnings.append("No speech was detected in this edit, so it has no captions.")
    return {"version": version_number, "duration": edited, "plan": plan, "warnings": warnings,
            "words": [asdict(word) for word in words] if project["captions"] else []}


def run_sales_job(job_id, paths, directory, platform, durations, instructions, captions, style, smart_mistakes, speech_mode):
    def update(stage, progress):
        with lock:
            jobs[job_id].update(status="processing", stage=stage, progress=round(min(99, max(0, progress)), 1))

    warnings = []
    try:
        source_words = []
        infos, moments, warnings = analyze(paths, directory, update, smart_mistakes, speech_mode == "preserve", source_words)
        project = {
            "paths": paths, "directory": directory, "infos": infos, "moments": moments,
            "platform": platform, "durations": durations, "instructions": instructions,
            "captions": captions, "caption_style": style, "outputs": [],
            "speech_mode": speech_mode,
            "source_words": source_words,
        }
        with lock:
            sales_projects[job_id] = project
        for index, duration in enumerate(durations):
            update(f"Planning video {index + 1} of {len(durations)}", 60 + 39 * index / len(durations))
            previous = [item["versions"][item["current"]]["plan"] for item in project["outputs"]]
            if speech_mode == "preserve":
                if index:
                    warnings.append("Created one video: different arrangements could change or omit your speech. Choose highlight editing for variations.")
                    break
                plan = {"moments": list(range(len(moments))), "approach": "speech-preserving edit", "warnings": []}
            else:
                plan = choose_sales_plan(project, duration, instructions, previous)
            if not plan:
                warnings.append(f"Created {index} of {len(durations)} videos: the local AI could not identify another sufficiently different edit.")
                break
            number = index + 1
            version = create_sales_version(
                project, number, plan, duration,
                lambda stage, fraction: update(f"{stage} {number} of {len(durations)}", 60 + 39 * (index + fraction) / len(durations)),
            )
            with lock:
                project["outputs"].append({"number": number, "versions": [version], "current": 0})
                jobs[job_id]["videos"] = sales_result(project)
        if not project["outputs"]:
            raise EditingError("The local AI could not identify an edit. Try again or add more footage.")
        with lock:
            jobs[job_id].update(status="complete", stage="Your videos are ready", progress=100,
                                videos=sales_result(project), warnings=warnings, finished_at=time.time())
    except Exception as error:
        logging.exception("Sales Studio processing failed")
        message = str(error) if isinstance(error, EditingError) else "Sales Studio could not process this project. Check the local terminal."
        with lock:
            project = sales_projects.get(job_id)
            if project and project["outputs"]:
                jobs[job_id].update(status="complete", stage="Some videos are ready", progress=100,
                                    videos=sales_result(project), warnings=[*warnings, message], finished_at=time.time())
            else:
                sales_projects.pop(job_id, None)
                jobs[job_id].update(status="failed", error=message, finished_at=time.time())


def run_sales_revision(job_id, number, instructions, regenerate):
    def update(stage, progress):
        with lock:
            jobs[job_id].update(status="processing", stage=stage, progress=round(progress * 99, 1))

    try:
        with lock:
            project = sales_projects[job_id]
            output = next(item for item in project["outputs"] if item["number"] == number)
            current = output["versions"][output["current"]]
            previous = [
                item["versions"][item["current"]]["plan"] for item in project["outputs"]
                if item["number"] != number or regenerate
            ]
        update("Planning your revision", .02)
        plan = choose_sales_plan(project, project["durations"][number - 1], instructions, previous, current["plan"])
        if not plan:
            raise EditingError("The local AI could not identify a sufficiently different edit. Your previous version is unchanged.")
        corrections = {}
        if project["captions"] and current["words"]:
            keys = [
                (moment_id, word_index)
                for moment_id in current["plan"]["moments"]
                for word_index in range(len(project["moments"][moment_id].words))
            ]
            if len(keys) != len(current["words"]):
                raise EditingError("The previous caption timings could not be matched. Your previous version is unchanged.")
            corrections = {key: word["text"] for key, word in zip(keys, current["words"])}
        version = create_sales_version(project, number, plan, project["durations"][number - 1],
                                       lambda stage, progress: update(stage, .1 + progress * .89), corrections)
        with lock:
            version["parent"] = output["current"]
            output["versions"].append(version)
            output["current"] = len(output["versions"]) - 1
            jobs[job_id].update(status="complete", stage="Your revised video is ready", progress=100,
                                videos=sales_result(project), operation_error=None, finished_at=time.time())
    except Exception as error:
        logging.exception("Sales revision failed")
        message = str(error) if isinstance(error, EditingError) else "Could not revise this video. Check the local terminal."
        with lock:
            jobs[job_id].update(status="complete", stage="Revision failed", progress=100,
                                operation_error=message, finished_at=time.time())


def run_sales_restore(job_id, number, segment, start, end):
    added = False

    def update(stage, progress):
        with lock:
            jobs[job_id].update(status="processing", stage=stage, progress=round(progress * 99, 1))

    try:
        with lock:
            project = sales_projects[job_id]
            output = next(item for item in project["outputs"] if item["number"] == number)
            parent = output["current"]
            current = output["versions"][parent]
            ids = current["plan"]["moments"]
            original = project["moments"][ids[segment]]
            others = [project["moments"][item] for pos, item in enumerate(ids)
                      if pos != segment and project["moments"][item].clip == original.clip]
            lower = max((item.end for item in others if item.end <= original.start), default=0)
            upper = min((item.start for item in others if item.start >= original.end),
                        default=project["infos"][original.clip]["duration"])
            words = project["source_words"][original.clip]
        if not (math.isfinite(start) and math.isfinite(end) and lower <= start <= original.start
                and original.end <= end <= upper and (start < original.start or end > original.end)):
            raise EditingError("Move an edge outward to restore footage without overlapping another clip.")
        for word in words:
            if word.start < start < word.end:
                start = max(lower, word.start - .05)
            if word.start < end < word.end:
                end = min(upper, word.end + .05)
        if any(word.start < start < word.end or word.start < end < word.end for word in words):
            raise EditingError("That edge is too close to another clip to restore without cutting a word.")
        restored = Moment(original.clip, start, end, original.description,
                          [word for word in words if word.start >= start and word.end <= end])
        corrections_by_word = {}
        if project["captions"] and current["words"]:
            previous_words = [(project["moments"][item].clip, word)
                              for item in ids for word in project["moments"][item].words]
            if len(previous_words) != len(current["words"]):
                raise EditingError("The previous captions could not be matched. Your video is unchanged.")
            corrections_by_word = {(clip, word.start, word.end): caption["text"]
                                   for (clip, word), caption in zip(previous_words, current["words"])}
        with lock:
            new_id = len(project["moments"])
            project["moments"].append(restored)
            added = True
        new_ids = list(ids)
        new_ids[segment] = new_id
        plan = {**current["plan"], "moments": new_ids}
        corrections = {
            (item, index): corrections_by_word[(moment.clip, word.start, word.end)]
            for item in new_ids for moment in [project["moments"][item]]
            for index, word in enumerate(moment.words)
            if (moment.clip, word.start, word.end) in corrections_by_word
        }
        version = create_sales_version(project, number, plan, project["durations"][number - 1], update, corrections)
        with lock:
            version["parent"] = parent
            output["versions"].append(version)
            output["current"] = len(output["versions"]) - 1
            jobs[job_id].update(status="complete", stage="Your restored video is ready", progress=100,
                                videos=sales_result(project), operation_error=None, finished_at=time.time())
    except Exception as error:
        if added:
            with lock:
                project["moments"].pop()
        logging.exception("Sales restoration failed")
        message = str(error) if isinstance(error, EditingError) else "Could not restore this footage. Check the local terminal."
        with lock:
            jobs[job_id].update(status="complete", stage="Restoration failed", progress=100,
                                operation_error=message, finished_at=time.time())


def run_sales_captions(job_id, number, words):
    directory = None
    created = False

    def update(progress):
        with lock:
            jobs[job_id].update(status="processing", stage="Updating captions", progress=round(progress * 99, 1))

    try:
        with lock:
            project = sales_projects[job_id]
            output = next(item for item in project["outputs"] if item["number"] == number)
            parent = output["current"]
            original = output["versions"][parent]
            version_number = len(output["versions"]) + 1
            directory = project["directory"] / f"sales-{number}-v{version_number}"
            source = project["directory"] / f"sales-{number}-v{original['version']}" / "uncaptioned.mp4"
        directory.mkdir()
        created = True
        shutil.copy2(source, directory / "uncaptioned.mp4")
        render_captions(directory, words, project["caption_style"], directory / "edited.mp4", update)
        version = {
            "version": version_number, "parent": parent, "duration": original["duration"], "plan": original["plan"],
            "warnings": original["warnings"], "words": [asdict(word) for word in words],
        }
        with lock:
            output["versions"].append(version)
            output["current"] = len(output["versions"]) - 1
            jobs[job_id].update(status="complete", stage="Your captions are ready", progress=100,
                                videos=sales_result(project), operation_error=None, finished_at=time.time())
    except Exception as error:
        if created and directory and directory.exists():
            shutil.rmtree(directory)
        logging.exception("Sales caption update failed")
        message = str(error) if isinstance(error, EditingError) else "Could not update captions. Check the local terminal."
        with lock:
            jobs[job_id].update(status="complete", stage="Caption update failed", progress=100,
                                operation_error=message, finished_at=time.time())


@app.post("/api/plan")
def create_plan(request: EditingInstructions):
    try:
        return interpret(request.instructions)
    except PlanningError as error:
        raise HTTPException(422, str(error)) from error


@app.get("/api/health")
def health():
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        return JSONResponse({"available": False, "detail": "FFmpeg and ffprobe are required on the local engine's PATH."}, status_code=503)
    return {"available": True, "sales_batches": True, "queued_uploads": True, "speech_preservation": True}


@app.post("/api/uploads", status_code=201)
def create_upload():
    upload_id = uuid.uuid4().hex
    directory = Path(storage.name) / f"upload-{upload_id}"
    directory.mkdir()
    with lock:
        uploads[upload_id] = {"clips": {}, "active": False, "updated": time.time()}
    return {"id": upload_id}


@app.post("/api/uploads/{upload_id}/clips/{clip_id}")
async def upload_clip(upload_id: str, clip_id: str, request: Request, extension: str):
    if not re.fullmatch(r"[a-f0-9]{32}", clip_id) or extension not in {"mp4", "mov"}:
        raise HTTPException(400, "Invalid clip identifier or file type.")
    size = int(request.headers["content-length"])
    if not size:
        raise HTTPException(400, "This video is empty.")
    with lock:
        upload = uploads.get(upload_id)
        if not upload:
            raise HTTPException(404, "This upload session expired. Select your clips again.")
        if upload["active"]:
            raise HTTPException(409, "Wait for the current upload to finish.")
        if clip_id in upload["clips"]:
            existing = upload["clips"][clip_id]
            if existing["size"] != size:
                raise HTTPException(409, "The retried clip does not match the previous upload.")
            upload["updated"] = time.time()
            return {key: existing["info"][key] for key in ("duration", "width", "height")}
        if len(upload["clips"]) >= MAX_CLIPS or sum(item["size"] for item in upload["clips"].values()) + size > MAX_UPLOAD:
            raise HTTPException(413, "A project can contain at most 20 clips and 2 GB.")
        upload["active"] = True
        upload["updated"] = time.time()
    directory = Path(storage.name) / f"upload-{upload_id}"
    path = directory / f"{clip_id}.{extension}"
    partial = directory / f"{clip_id}.part"
    try:
        received = 0
        with partial.open("wb") as target:
            async for chunk in request.stream():
                received += len(chunk)
                if received > size:
                    raise HTTPException(413, "The video exceeds its declared size.")
                target.write(chunk)
        if received != size:
            raise HTTPException(400, "The upload was interrupted. Retry this clip.")
        partial.replace(path)
        try:
            info = await asyncio.to_thread(probe, path)
        except EditingError as error:
            raise HTTPException(422, str(error)) from error
        with lock:
            upload["clips"][clip_id] = {"path": path, "size": size, "info": info, "preview_lock": threading.Lock()}
        return {"duration": info["duration"], "width": info["width"], "height": info["height"]}
    except BaseException:
        partial.unlink(missing_ok=True)
        path.unlink(missing_ok=True)
        raise
    finally:
        with lock:
            upload["active"] = False
            upload["updated"] = time.time()


@app.delete("/api/uploads/{upload_id}/clips/{clip_id}")
def delete_upload_clip(upload_id: str, clip_id: str):
    with lock:
        upload = uploads.get(upload_id)
        if not upload:
            raise HTTPException(404, "This upload session expired.")
        if upload["active"]:
            raise HTTPException(409, "Wait for the current upload to finish.")
        clip = upload["clips"].pop(clip_id, None)
        upload["updated"] = time.time()
    if clip:
        with clip["preview_lock"]:
            clip["path"].unlink(missing_ok=True)
            clip["path"].with_suffix(".jpg").unlink(missing_ok=True)
            clip["path"].with_suffix(".preview.mp4").unlink(missing_ok=True)
    return {"deleted": bool(clip)}


def uploaded_clip(upload_id, clip_id):
    with lock:
        upload = uploads.get(upload_id)
        clip = upload["clips"].get(clip_id) if upload else None
        if not clip:
            raise HTTPException(404, "This uploaded clip is no longer available.")
        upload["updated"] = time.time()
        return clip


@app.get("/api/uploads/{upload_id}/clips/{clip_id}/thumbnail")
def upload_thumbnail(upload_id: str, clip_id: str):
    clip = uploaded_clip(upload_id, clip_id)
    thumbnail = clip["path"].with_suffix(".jpg")
    with clip["preview_lock"]:
        if not thumbnail.exists():
            try:
                result = subprocess.run(
                    ["ffmpeg", "-v", "error", "-nostdin", "-protocol_whitelist", "file,pipe", "-f", "mov",
                     "-i", str(clip["path"]), "-frames:v", "1",
                     "-vf", "scale=240:240:force_original_aspect_ratio=decrease", "-y", str(thumbnail)],
                    capture_output=True, timeout=60,
                )
            except subprocess.TimeoutExpired as error:
                thumbnail.unlink(missing_ok=True)
                raise HTTPException(504, "Creating this thumbnail took too long.") from error
            if result.returncode:
                thumbnail.unlink(missing_ok=True)
                logging.warning("Thumbnail generation failed: %s", result.stderr.decode(errors="replace")[-2000:])
                raise HTTPException(422, "Could not create a thumbnail for this clip.")
    return FileResponse(thumbnail, media_type="image/jpeg")


@app.get("/api/uploads/{upload_id}/clips/{clip_id}/preview")
def upload_preview(upload_id: str, clip_id: str):
    clip = uploaded_clip(upload_id, clip_id)
    preview = clip["path"].with_suffix(".preview.mp4")
    temporary = clip["path"].with_suffix(".preview-part.mp4")
    with clip["preview_lock"]:
        if not preview.exists():
            try:
                try:
                    result = subprocess.run(
                        ["ffmpeg", "-v", "error", "-nostdin", "-protocol_whitelist", "file,pipe", "-f", "mov",
                         "-i", str(clip["path"]), "-map", "0:v:0", "-map", "0:a:0?",
                         "-vf", "scale='min(720,iw)':'min(720,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2",
                         "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
                         "-c:a", "aac", "-movflags", "+faststart", "-y", str(temporary)],
                        capture_output=True, timeout=600,
                    )
                except subprocess.TimeoutExpired as error:
                    raise HTTPException(504, "Creating a compatible preview took too long.") from error
                if result.returncode:
                    logging.warning("Preview conversion failed: %s", result.stderr.decode(errors="replace")[-2000:])
                    raise HTTPException(422, "Could not create a compatible preview for this clip.")
                temporary.replace(preview)
            finally:
                temporary.unlink(missing_ok=True)
    return FileResponse(preview, media_type="video/mp4")


@app.post("/api/jobs", status_code=202)
async def create_job(
    files: list[UploadFile] = File(default=[]),
    captions: bool = Form(False),
    caption_style: Literal["minimal", "bold", "highlighted"] = Form("minimal"),
    smart_mistakes: bool = Form(True),
    plan: str = Form(""),
    studio: Literal["creative", "sales"] = Form("creative"),
    platform: str = Form(""),
    durations: str = Form(""),
    instructions: str = Form(""),
    speech_mode: Literal["highlights", "preserve"] = Form("highlights"),
    upload_id: str = Form(""),
    clip_ids: str = Form(""),
):
    ids = None
    if upload_id:
        try:
            ids = json.loads(clip_ids)
        except ValueError as error:
            raise HTTPException(400, "Invalid uploaded clip selection.") from error
        if (files or not isinstance(ids, list) or not 1 <= len(ids) <= MAX_CLIPS
                or any(not isinstance(item, str) or not re.fullmatch(r"[a-f0-9]{32}", item) for item in ids)
                or len(set(ids)) != len(ids)):
            raise HTTPException(400, "Choose between 1 and 20 distinct uploaded clips.")
    elif not files or len(files) > MAX_CLIPS:
        raise HTTPException(400, f"Choose between 1 and {MAX_CLIPS} clips.")
    if any(Path(file.filename or "").suffix.lower() not in {".mp4", ".mov"} for file in files):
        raise HTTPException(400, "Only MP4 and MOV files are supported.")
    parsed_plan = None
    requested_durations = None
    if studio == "sales":
        if platform not in PLATFORMS:
            raise HTTPException(400, "Choose a valid platform.")
        if len(instructions) > 2000:
            raise HTTPException(400, "Editing instructions must be 2,000 characters or fewer.")
        if speech_mode == "preserve" and instructions.strip():
            raise HTTPException(400, "Custom footage selection isn't available with Keep my speech. Choose highlights to use instructions.")
        try:
            requested_durations = json.loads(durations)
        except ValueError as error:
            raise HTTPException(400, "Choose a duration for each video.") from error
        if (
            not isinstance(requested_durations, list) or not 1 <= len(requested_durations) <= 5
            or any(value is not None and (
                isinstance(value, bool) or not isinstance(value, (int, float))
                or not 1 <= value <= 3600
            ) for value in requested_durations)
        ):
            raise HTTPException(400, "Choose one to five durations between 1 second and 1 hour, or Let AI Decide.")
        if plan:
            raise HTTPException(400, "Creative Studio plans cannot be applied to a Sales batch.")
    if plan:
        if len(plan) > 10000:
            raise HTTPException(400, "The editing plan is too large.")
        try:
            parsed_plan = validate_plan(json.loads(plan))
        except (ValueError, PlanningError) as error:
            raise HTTPException(400, str(error)) from error
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise HTTPException(503, "FFmpeg and ffprobe are not available on the local engine.")
    job_id = uuid.uuid4().hex
    with lock:
        if sum(job["status"] in {"uploading", "queued", "processing"} for job in jobs.values()) >= 3:
            raise HTTPException(429, "The local engine is busy. Please try again shortly.")
        jobs[job_id] = {"status": "uploading", "stage": "Receiving clips", "progress": 0, "studio": studio,
                        "speech_mode": speech_mode if studio == "sales" else None}
    directory = Path(storage.name) / job_id
    directory.mkdir()
    paths = []
    try:
        if ids is not None:
            with lock:
                upload = uploads.get(upload_id)
                if not upload:
                    raise HTTPException(404, "The upload session expired. Retry your clips before creating the video.")
                if upload["active"] or any(item not in upload["clips"] for item in ids):
                    raise HTTPException(400, "An uploaded clip is missing or still uploading. Retry the upload.")
                for index, item in enumerate(ids):
                    source = upload["clips"][item]["path"]
                    path = directory / f"clip-{index}{source.suffix}"
                    try:
                        os.link(source, path)
                    except OSError:
                        shutil.copyfile(source, path)
                    paths.append(path)
                upload["updated"] = time.time()
        else:
            total = 0
            for index, file in enumerate(files):
                path = directory / f"clip-{index}{Path(file.filename).suffix.lower()}"
                paths.append(path)
                with path.open("wb") as target:
                    while chunk := await file.read(1024 * 1024):
                        total += len(chunk)
                        if total > MAX_UPLOAD:
                            raise HTTPException(413, "The combined upload must be under 2 GB.")
                        target.write(chunk)
                await file.close()
        with lock:
            jobs[job_id].update(status="queued", stage="Waiting to start")
        if studio == "sales":
            executor.submit(run_sales_job, job_id, paths, directory, platform, requested_durations,
                            instructions.strip(), captions, caption_style, smart_mistakes, speech_mode)
        else:
            executor.submit(run_job, job_id, paths, directory, captions, caption_style, smart_mistakes, parsed_plan)
    except BaseException:
        with lock:
            jobs.pop(job_id, None)
        shutil.rmtree(directory)
        raise
    return {"id": job_id}


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    with lock:
        job = jobs.get(job_id)
        if not job:
            raise HTTPException(404, "This video has expired or could not be found.")
        return {key: value for key, value in job.items() if key != "finished_at"}


@app.post("/api/jobs/{job_id}/captions", status_code=202)
def correct_captions(job_id: str, corrections: CaptionCorrections):
    with lock:
        job = jobs.get(job_id)
        if not job:
            raise HTTPException(404, "This video has expired or could not be found.")
        if job.get("studio") == "sales":
            raise HTTPException(400, "Caption corrections are not yet available for Sales Studio videos.")
        if job["status"] != "complete":
            raise HTTPException(409, "Wait until the current edit has finished.")
        existing = job.get("words", [])
        words = validate_caption_corrections(existing, corrections.texts)
        if sum(item["status"] in {"uploading", "queued", "processing"} for item in jobs.values()) >= 3:
            raise HTTPException(429, "The local engine is busy. Please try again shortly.")
        style = job["caption_style"]
        job.pop("finished_at", None)
        job.update(status="queued", stage="Waiting to update captions", progress=0, caption_error=None)
        executor.submit(run_caption_job, job_id, words, style, Path(storage.name) / job_id)
    return {"id": job_id}


def validate_caption_corrections(existing, texts):
    if not existing:
        raise HTTPException(400, "There are no captions to correct for this video.")
    if len(texts) != len(existing):
        raise HTTPException(400, "Caption corrections must match the original words.")
    if any(len(text) > 200 or "\n" in text or "\r" in text for text in texts):
        raise HTTPException(400, "Each caption correction must be a single line of 200 characters or fewer.")
    if not any(text.strip() for text in texts):
        raise HTTPException(400, "Keep at least one caption, or turn captions off and create the video again.")
    return [
        Word(item["start"], item["end"], item["text"][:len(item["text"]) - len(item["text"].lstrip())] + text.strip(), item.get("probability", 1.0))
        for item, text in zip(existing, texts)
    ]


@app.get("/api/jobs/{job_id}/video")
def job_video(job_id: str, download: bool = False):
    with lock:
        job = jobs.get(job_id)
        if not job or job["status"] != "complete" or job.get("studio") == "sales":
            raise HTTPException(404, "This video is not available.")
    return FileResponse(
        Path(storage.name) / job_id / "edited.mp4", media_type="video/mp4",
        filename="editelle-video.mp4", content_disposition_type="attachment" if download else "inline",
    )


@app.post("/api/jobs/{job_id}/sales/{number}/revise", status_code=202)
def revise_sales_video(job_id: str, number: int, request: SalesRevision):
    instructions = request.instructions.strip()
    if len(instructions) > 2000 or (not instructions and not request.regenerate):
        raise HTTPException(400, "Enter revision instructions of up to 2,000 characters.")
    with lock:
        job = jobs.get(job_id)
        project = sales_projects.get(job_id)
        if not job or not project:
            raise HTTPException(404, "This Sales Studio project has expired or could not be found.")
        if job["status"] != "complete":
            raise HTTPException(409, "Wait until the current edit has finished.")
        if project.get("speech_mode") == "preserve":
            raise HTTPException(400, "Rearranging this edit could change your speech. Create a highlight edit to use revisions or regeneration.")
        if not any(item["number"] == number for item in project["outputs"]):
            raise HTTPException(404, "This video could not be found.")
        if sum(item["status"] in {"uploading", "queued", "processing"} for item in jobs.values()) >= 3:
            raise HTTPException(429, "The local engine is busy. Please try again shortly.")
        job.pop("finished_at", None)
        job.update(status="queued", stage="Waiting to revise", progress=0, operation_error=None)
        executor.submit(run_sales_revision, job_id, number, instructions or project["instructions"], request.regenerate)
    return {"id": job_id}


@app.post("/api/jobs/{job_id}/sales/{number}/restore", status_code=202)
def restore_sales_video(job_id: str, number: int, request: SalesRestore):
    with lock:
        job = jobs.get(job_id)
        project = sales_projects.get(job_id)
        if not job or not project:
            raise HTTPException(404, "This Sales Studio project has expired or could not be found.")
        if job["status"] != "complete":
            raise HTTPException(409, "Wait until the current edit has finished.")
        if project.get("speech_mode") != "preserve":
            raise HTTPException(400, "Timeline restoration is available for Keep my speech edits.")
        output = next((item for item in project["outputs"] if item["number"] == number), None)
        if not output or not 0 <= request.segment < len(output["versions"][output["current"]]["plan"]["moments"]):
            raise HTTPException(404, "This video segment could not be found.")
        if not math.isfinite(request.start) or not math.isfinite(request.end):
            raise HTTPException(400, "Choose valid timeline positions.")
        if sum(item["status"] in {"uploading", "queued", "processing"} for item in jobs.values()) >= 3:
            raise HTTPException(429, "The local engine is busy. Please try again shortly.")
        job.pop("finished_at", None)
        job.update(status="queued", stage="Waiting to restore footage", progress=0, operation_error=None)
        executor.submit(run_sales_restore, job_id, number, request.segment, request.start, request.end)
    return {"id": job_id}


@app.post("/api/jobs/{job_id}/sales/{number}/captions", status_code=202)
def correct_sales_captions(job_id: str, number: int, corrections: CaptionCorrections):
    with lock:
        job = jobs.get(job_id)
        project = sales_projects.get(job_id)
        if not job or not project:
            raise HTTPException(404, "This Sales Studio project has expired or could not be found.")
        if job["status"] != "complete":
            raise HTTPException(409, "Wait until the current edit has finished.")
        output = next((item for item in project["outputs"] if item["number"] == number), None)
        if not output:
            raise HTTPException(404, "This video could not be found.")
        words = validate_caption_corrections(output["versions"][output["current"]]["words"], corrections.texts)
        if sum(item["status"] in {"uploading", "queued", "processing"} for item in jobs.values()) >= 3:
            raise HTTPException(429, "The local engine is busy. Please try again shortly.")
        job.pop("finished_at", None)
        job.update(status="queued", stage="Waiting to update captions", progress=0, operation_error=None)
        executor.submit(run_sales_captions, job_id, number, words)
    return {"id": job_id}


@app.post("/api/jobs/{job_id}/sales/{number}/undo")
def undo_sales_video(job_id: str, number: int):
    with lock:
        job = jobs.get(job_id)
        project = sales_projects.get(job_id)
        if not job or not project:
            raise HTTPException(404, "This Sales Studio project has expired or could not be found.")
        if job["status"] != "complete":
            raise HTTPException(409, "Wait until the current edit has finished.")
        output = next((item for item in project["outputs"] if item["number"] == number), None)
        if not output:
            raise HTTPException(404, "This video could not be found.")
        parent = output["versions"][output["current"]].get("parent")
        if parent is None:
            raise HTTPException(400, "There is no previous version to restore.")
        output["current"] = parent
        job.update(videos=sales_result(project), operation_error=None, finished_at=time.time())
        return {"videos": job["videos"]}


@app.get("/api/jobs/{job_id}/sales/{number}/video")
def sales_video(job_id: str, number: int, download: bool = False):
    with lock:
        project = sales_projects.get(job_id)
        if not project:
            raise HTTPException(404, "This Sales Studio project has expired or could not be found.")
        output = next((item for item in project["outputs"] if item["number"] == number), None)
        if not output:
            raise HTTPException(404, "This video could not be found.")
        version = output["versions"][output["current"]]["version"]
        path = project["directory"] / f"sales-{number}-v{version}" / "edited.mp4"
    return FileResponse(path, media_type="video/mp4", filename=f"editelle-sales-{number}.mp4",
                        content_disposition_type="attachment" if download else "inline")


@app.get("/api/jobs/{job_id}/sales/download")
def sales_download_all(job_id: str):
    with lock:
        project = sales_projects.get(job_id)
        if not project or not project["outputs"]:
            raise HTTPException(404, "This Sales Studio project has expired or could not be found.")
        paths = [
            (item["number"], project["directory"] / f"sales-{item['number']}-v{item['versions'][item['current']]['version']}" / "edited.mp4")
            for item in project["outputs"]
        ]
        archive = project["directory"] / f"batch-{uuid.uuid4().hex}.zip"
    try:
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED) as target:
            for number, path in paths:
                target.write(path, f"editelle-sales-{number}.mp4")
    except OSError as error:
        archive.unlink(missing_ok=True)
        logging.exception("Could not prepare Sales Studio download")
        raise HTTPException(500, "Could not prepare the batch download. Check disk space and the local terminal.") from error
    return FileResponse(archive, media_type="application/zip", filename="editelle-sales-batch.zip",
                        background=BackgroundTask(archive.unlink, missing_ok=True))


app.mount("/", StaticFiles(directory=ROOT / "public", html=True), name="site")
