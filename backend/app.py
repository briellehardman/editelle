import asyncio
import json
import logging
import shutil
import tempfile
import threading
import time
import uuid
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

from backend.captions import Word
from backend.engine import EditingError, edit, render_captions
from backend.planner import PlanningError, interpret, validate_plan

ROOT = Path(__file__).resolve().parent.parent
ORIGINS = {"https://briellehardman.github.io", "http://localhost:8000", "http://127.0.0.1:8000"}
MAX_UPLOAD = 2 * 1024 * 1024 * 1024
MAX_CAPTION_BODY = 2 * 1024 * 1024
MAX_CLIPS = 20
JOB_TTL = 60 * 60
jobs = {}
lock = threading.Lock()
executor = ThreadPoolExecutor(max_workers=1)
storage = tempfile.TemporaryDirectory(prefix="editelle-")


def remove_expired():
    now = time.time()
    with lock:
        expired = [key for key, job in jobs.items() if job.get("finished_at") and now - job["finished_at"] > JOB_TTL]
        for key in expired:
            del jobs[key]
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
            if request.url.path == "/api/plan" and size > 10000:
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
    return {"available": True}


@app.post("/api/jobs", status_code=202)
async def create_job(
    files: list[UploadFile] = File(...),
    captions: bool = Form(False),
    caption_style: Literal["minimal", "bold", "highlighted"] = Form("minimal"),
    smart_mistakes: bool = Form(True),
    plan: str = Form(""),
):
    if not files or len(files) > MAX_CLIPS:
        raise HTTPException(400, f"Choose between 1 and {MAX_CLIPS} clips.")
    if any(Path(file.filename or "").suffix.lower() not in {".mp4", ".mov"} for file in files):
        raise HTTPException(400, "Only MP4 and MOV files are supported.")
    parsed_plan = None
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
        jobs[job_id] = {"status": "uploading", "stage": "Receiving clips", "progress": 0}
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
        if job["status"] != "complete":
            raise HTTPException(409, "Wait until the current edit has finished.")
        existing = job.get("words", [])
        if not existing:
            raise HTTPException(400, "There are no captions to correct for this video.")
        if len(corrections.texts) != len(existing):
            raise HTTPException(400, "Caption corrections must match the original words.")
        if any(len(text) > 200 or "\n" in text or "\r" in text for text in corrections.texts):
            raise HTTPException(400, "Each caption correction must be a single line of 200 characters or fewer.")
        if not any(text.strip() for text in corrections.texts):
            raise HTTPException(400, "Keep at least one caption, or turn captions off and create the video again.")
        if sum(item["status"] in {"uploading", "queued", "processing"} for item in jobs.values()) >= 3:
            raise HTTPException(429, "The local engine is busy. Please try again shortly.")
        words = [
            Word(item["start"], item["end"], item["text"][:len(item["text"]) - len(item["text"].lstrip())] + text.strip(), item.get("probability", 1.0))
            for item, text in zip(existing, corrections.texts)
        ]
        style = job["caption_style"]
        job.pop("finished_at", None)
        job.update(status="queued", stage="Waiting to update captions", progress=0, caption_error=None)
        executor.submit(run_caption_job, job_id, words, style, Path(storage.name) / job_id)
    return {"id": job_id}


@app.get("/api/jobs/{job_id}/video")
def job_video(job_id: str, download: bool = False):
    with lock:
        job = jobs.get(job_id)
        if not job or job["status"] != "complete":
            raise HTTPException(404, "This video is not available.")
    return FileResponse(
        Path(storage.name) / job_id / "edited.mp4", media_type="video/mp4",
        filename="editelle-video.mp4", content_disposition_type="attachment" if download else "inline",
    )


app.mount("/", StaticFiles(directory=ROOT / "public", html=True), name="site")
