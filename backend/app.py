import asyncio
import json
import logging
import shutil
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
from backend.engine import EditingError, edit, render_captions
from backend.planner import PlanningError, interpret, validate_plan
from backend.sales import PLATFORMS, InvalidSalesPlan, analyze, fit_duration, plan_video, render_video

ROOT = Path(__file__).resolve().parent.parent
ORIGINS = {"https://briellehardman.github.io", "http://localhost:8000", "http://127.0.0.1:8000"}
MAX_UPLOAD = 2 * 1024 * 1024 * 1024
MAX_CAPTION_BODY = 2 * 1024 * 1024
MAX_CLIPS = 20
JOB_TTL = 60 * 60
jobs = {}
sales_projects = {}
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
    for key in expired:
        shutil.rmtree(Path(storage.name) / key, ignore_errors=False)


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
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
app.add_middleware(
    CORSMiddleware, allow_origins=list(ORIGINS), allow_methods=["GET", "POST"],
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
            if (request.url.path == "/api/plan" or request.url.path.endswith("/revise")) and size > 16000:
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


def sales_result(project):
    results = []
    for output in project["outputs"]:
        version = output["versions"][output["current"]]
        results.append({
            "number": output["number"], "version": version["version"], "duration": version["duration"],
            "approach": version["plan"]["approach"], "warnings": version["warnings"],
            "can_undo": version.get("parent") is not None,
            "words": version["words"],
        })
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
        warnings.append(f"Requested {duration:g} {unit}; the available complete moments produced {edited:.1f} seconds.")
    if project["captions"] and not words:
        warnings.append("No speech was detected in this edit, so it has no captions.")
    return {"version": version_number, "duration": edited, "plan": plan, "warnings": warnings,
            "words": [asdict(word) for word in words] if project["captions"] else []}


def run_sales_job(job_id, paths, directory, platform, durations, instructions, captions, style, smart_mistakes):
    def update(stage, progress):
        with lock:
            jobs[job_id].update(status="processing", stage=stage, progress=round(min(99, max(0, progress)), 1))

    warnings = []
    try:
        infos, moments, warnings = analyze(paths, directory, update, smart_mistakes)
        project = {
            "paths": paths, "directory": directory, "infos": infos, "moments": moments,
            "platform": platform, "durations": durations, "instructions": instructions,
            "captions": captions, "caption_style": style, "outputs": [],
        }
        with lock:
            sales_projects[job_id] = project
        for index, duration in enumerate(durations):
            update(f"Planning video {index + 1} of {len(durations)}", 60 + 39 * index / len(durations))
            previous = [item["versions"][item["current"]]["plan"] for item in project["outputs"]]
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
    return {"available": True, "sales_batches": True}


@app.post("/api/jobs", status_code=202)
async def create_job(
    files: list[UploadFile] = File(...),
    captions: bool = Form(False),
    caption_style: Literal["minimal", "bold", "highlighted"] = Form("minimal"),
    smart_mistakes: bool = Form(True),
    plan: str = Form(""),
    studio: Literal["creative", "sales"] = Form("creative"),
    platform: str = Form(""),
    durations: str = Form(""),
    instructions: str = Form(""),
):
    if not files or len(files) > MAX_CLIPS:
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
        jobs[job_id] = {"status": "uploading", "stage": "Receiving clips", "progress": 0, "studio": studio}
    directory = Path(storage.name) / job_id
    directory.mkdir()
    paths = []
    try:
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
                            instructions.strip(), captions, caption_style, smart_mistakes)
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
        if not any(item["number"] == number for item in project["outputs"]):
            raise HTTPException(404, "This video could not be found.")
        if sum(item["status"] in {"uploading", "queued", "processing"} for item in jobs.values()) >= 3:
            raise HTTPException(429, "The local engine is busy. Please try again shortly.")
        job.pop("finished_at", None)
        job.update(status="queued", stage="Waiting to revise", progress=0, operation_error=None)
        executor.submit(run_sales_revision, job_id, number, instructions or project["instructions"], request.regenerate)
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
