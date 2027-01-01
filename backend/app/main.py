"""Real2Anime Studio backend — FastAPI service around AnimeGANv3 ONNX inference.

Endpoints
---------
GET  /health
GET  /styles
POST /jobs
GET  /jobs/{job_id}
GET  /jobs/{job_id}/download
DELETE /jobs/{job_id}
"""
from __future__ import annotations

import os
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from .config import Settings
from .jobs import TERMINAL_STATUSES, JobStore, RateLimiter, run_job
from .media import MediaError, ffmpeg_version, probe
from .models import STYLES, ModelManager

VERSION = "1.0.0"
ALLOWED_EXTENSIONS = {".mp4", ".mov", ".webm", ".mkv", ".m4v", ".avi", ".3gp"}
ALLOWED_QUALITIES = {480, 720, 1080}
CHUNK = 1024 * 1024

_INTERNAL_FIELDS = {"input_path", "output_path", "cancel_requested"}
# 128-bit random job ids double as unguessable capability tokens: a job (and
# its files) can only be reached by someone who was given the id.
JOB_ID_RE = re.compile(r"^[a-f0-9]{32}$")


def public_job(job: dict) -> dict:
    """Job view for clients: never leaks server filesystem paths."""
    out = {k: v for k, v in job.items() if k not in _INTERNAL_FIELDS}
    if isinstance(out.get("input"), dict):
        out["input"] = {k: v for k, v in out["input"].items() if k != "path"}
    return out


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.ensure_dirs()
        store = JobStore(settings)          # also fails any job interrupted by a restart
        models = ModelManager(settings.model_dir)
        executor = ThreadPoolExecutor(max_workers=settings.workers, thread_name_prefix="r2a")
        stop = threading.Event()

        def _cleanup_loop() -> None:
            while not stop.wait(30):
                try:
                    store.cleanup_expired()
                except Exception:  # cleanup must never kill the server
                    pass

        threading.Thread(target=_cleanup_loop, name="r2a-cleanup", daemon=True).start()
        app.state.settings = settings
        app.state.store = store
        app.state.models = models
        app.state.executor = executor
        app.state.limiter = RateLimiter(settings.max_jobs_per_hour, window_s=3600)
        try:
            yield
        finally:
            stop.set()
            executor.shutdown(wait=False, cancel_futures=True)

    app = FastAPI(title="Real2Anime Studio API", version=VERSION, lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.origin_list,
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    def store() -> JobStore:
        return app.state.store

    def models() -> ModelManager:
        return app.state.models

    def get_job_or_404(job_id: str) -> dict:
        # Reject anything that is not a well-formed id (blocks path tricks).
        if not JOB_ID_RE.match(job_id or ""):
            raise HTTPException(status_code=404, detail="Job not found")
        job = store().get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found")
        return job

    # ------------------------------------------------------------------ meta
    @app.get("/")
    def root() -> dict:
        return {
            "name": "Real2Anime Studio API",
            "version": VERSION,
            "endpoints": ["/health", "/styles", "/jobs", "/jobs/{job_id}", "/jobs/{job_id}/download"],
            "docs": "/docs",
        }

    @app.get("/health")
    def health() -> dict:
        model_status = models().status()
        ffmpeg = ffmpeg_version()
        ready = ffmpeg is not None and any(m["available"] for m in model_status.values())
        return {
            "status": "ok" if ready else "degraded",
            "version": VERSION,
            "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "ffmpeg": ffmpeg,
            "models": model_status,
            "limits": {
                "max_upload_mb": settings.max_upload_mb,
                "max_duration_s": settings.max_duration_s,
                "max_edge": settings.max_edge,
                "job_ttl_s": settings.job_ttl_s,
                "workers": settings.workers,
                "max_queue": settings.max_queue,
                "max_jobs_per_hour": settings.max_jobs_per_hour,
            },
            "queue": {"active": store().active_count(), "max": settings.max_queue},
        }

    @app.get("/styles")
    def styles() -> dict:
        model_status = models().status()
        return {
            "styles": [
                {
                    "id": s["id"],
                    "name": s["name"],
                    "description": s["description"],
                    "available": model_status[s["id"]]["available"],
                    "model_file": s["model_file"],
                    "max_edge": settings.max_edge,
                }
                for s in STYLES.values()
            ]
        }

    # ------------------------------------------------------------------ jobs
    @app.post("/jobs", status_code=202)
    async def create_job(
        request: Request,
        file: UploadFile = File(...),
        style: str = Form("hayao"),
        quality: int = Form(720),
    ) -> dict:
        style = (style or "").strip().lower()
        if style not in STYLES:
            raise HTTPException(status_code=422, detail=f"Unknown style. Available: {', '.join(STYLES)}")
        if quality not in ALLOWED_QUALITIES:
            raise HTTPException(status_code=422, detail="quality must be 480, 720 or 1080")
        if not models().available(style):
            raise HTTPException(status_code=503, detail=f"Model for style '{style}' is not installed on the server")

        # ---- admission control: one shared CPU, public endpoint ----
        if store().active_count() >= settings.max_queue:
            raise HTTPException(status_code=429, detail="The conversion queue is full. Please try again in a few minutes.")
        client_ip = request.client.host if request.client else "unknown"
        if not app.state.limiter.allow(client_ip):
            raise HTTPException(status_code=429, detail="Too many conversions from this device. Try again later.")

        original_name = os.path.basename(file.filename or "video")
        extension = Path(original_name).suffix.lower()
        content_type = (file.content_type or "").lower()
        if extension not in ALLOWED_EXTENSIONS and not content_type.startswith("video/"):
            raise HTTPException(
                status_code=415,
                detail="Unsupported file type. Upload MP4, MOV, WEBM, MKV, M4V or AVI.",
            )
        if extension not in ALLOWED_EXTENSIONS:
            extension = ".mp4"

        job_id = uuid.uuid4().hex
        job_dir = store().job_dir(job_id)
        job_dir.mkdir(parents=True, exist_ok=True)
        destination = job_dir / f"input{extension}"

        limit = settings.max_upload_mb * 1024 * 1024
        size = 0
        try:
            with open(destination, "wb") as out:
                while True:
                    chunk = await file.read(CHUNK)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > limit:
                        raise HTTPException(
                            status_code=413,
                            detail=f"File is larger than the {settings.max_upload_mb} MB limit.",
                        )
                    out.write(chunk)
        except HTTPException:
            import shutil

            shutil.rmtree(job_dir, ignore_errors=True)
            raise
        except Exception as exc:  # broken/aborted upload: clean up, never leak a folder
            import shutil

            shutil.rmtree(job_dir, ignore_errors=True)
            raise HTTPException(status_code=400, detail=f"Upload was interrupted ({type(exc).__name__}).")
        finally:
            await file.close()

        if size == 0:
            import shutil

            shutil.rmtree(job_dir, ignore_errors=True)
            raise HTTPException(status_code=400, detail="Uploaded file is empty.")

        try:
            info = probe(destination)
        except MediaError as exc:
            import shutil

            shutil.rmtree(job_dir, ignore_errors=True)
            raise HTTPException(status_code=422, detail=f"That file is not a readable video ({exc}).")

        if info["duration_s"] and info["duration_s"] > settings.max_duration_s:
            import shutil

            shutil.rmtree(job_dir, ignore_errors=True)
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Video is {info['duration_s']:.1f}s long; the server limit is "
                    f"{settings.max_duration_s:.0f}s."
                ),
            )

        effective_edge = min(int(quality), settings.max_edge)
        record = {
            "style": style,
            "style_name": STYLES[style]["name"],
            "quality": int(quality),
            "max_edge": effective_edge,
            "input": {
                "name": original_name,
                "size_bytes": size,
                "path": str(destination),
                "width": info["width"],
                "height": info["height"],
                "fps": info["fps"],
                "duration_s": info["duration_s"],
                "has_audio": info["has_audio"],
                "audio_codec": info["audio_codec"],
            },
            "output": None,
            "error": None,
        }
        created = store().create(job_id, record)
        app.state.executor.submit(run_job, job_id, store(), models())
        return public_job(created)

    @app.get("/jobs/{job_id}")
    def get_job(job_id: str) -> dict:
        return public_job(get_job_or_404(job_id))

    @app.get("/jobs/{job_id}/download")
    def download_job(job_id: str) -> FileResponse:
        job = get_job_or_404(job_id)
        if job.get("status") != "done":
            raise HTTPException(
                status_code=409,
                detail=f"Job is not ready (status: {job.get('status')}).",
            )
        path = Path(job.get("output_path") or "")
        if not path.is_file():
            raise HTTPException(status_code=410, detail="Output file is no longer available (expired).")
        return FileResponse(
            path,
            media_type="video/mp4",
            filename=f"real2anime_{job.get('style', 'anime')}.mp4",
        )

    @app.delete("/jobs/{job_id}")
    def delete_job(job_id: str) -> dict:
        job = get_job_or_404(job_id)
        if job.get("status") in TERMINAL_STATUSES:
            store().delete(job_id)
            return {"id": job_id, "deleted": True}
        store().request_cancel(job_id)
        return {"id": job_id, "deleted": False, "status": "cancelling"}

    return app


app = create_app()


if __name__ == "__main__":  # pragma: no cover
    import uvicorn

    uvicorn.run("app.main:app", host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
