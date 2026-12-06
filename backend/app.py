import asyncio
import logging
import shutil
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from backend.engine import EditingError, edit

ROOT = Path(__file__).resolve().parent.parent
ORIGINS = {"https://briellehardman.github.io", "http://localhost:8000", "http://127.0.0.1:8000"}
MAX_UPLOAD = 2 * 1024 * 1024 * 1024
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
            if size > MAX_UPLOAD or size < 0:
                return JSONResponse({"detail": "The combined upload must be under 2 GB."}, status_code=413)
    response = await call_next(request)
    if request.headers.get("access-control-request-private-network") == "true" and request.headers.get("origin") in ORIGINS:
        response.headers["Access-Control-Allow-Private-Network"] = "true"
    return response


def run_job(job_id, paths, directory):
    def update(stage, progress):
        with lock:
            jobs[job_id].update(stage=stage, progress=round(min(99, max(0, progress)), 1), status="processing")

    try:
        original, edited, warnings = edit(paths, directory, update)
        with lock:
            jobs[job_id].update(
                status="complete", stage="Your video is ready", progress=100,
                original_duration=original, edited_duration=edited, warnings=warnings,
                finished_at=time.time(),
            )
    except EditingError as error:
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


@app.get("/api/health")
def health():
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        return JSONResponse({"available": False, "detail": "FFmpeg and ffprobe are required on the local engine's PATH."}, status_code=503)
    return {"available": True}


@app.post("/api/jobs", status_code=202)
async def create_job(files: list[UploadFile] = File(...)):
    if not files or len(files) > MAX_CLIPS:
        raise HTTPException(400, f"Choose between 1 and {MAX_CLIPS} clips.")
    if any(Path(file.filename or "").suffix.lower() not in {".mp4", ".mov"} for file in files):
        raise HTTPException(400, "Only MP4 and MOV files are supported.")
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
        executor.submit(run_job, job_id, paths, directory)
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
