"""Disk-backed job store plus the worker that runs one conversion."""
from __future__ import annotations

import json
import shutil
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import Settings
from .models import STYLES, ModelManager
from .pipeline import PipelineError, convert_video

TERMINAL_STATUSES = {"done", "failed", "cancelled"}
ACTIVE_STATUSES = {"queued", "processing"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class JobStore:
    """One folder per job: job.json + input file + output.mp4."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._lock = threading.RLock()
        self._jobs: dict[str, dict[str, Any]] = {}
        settings.ensure_dirs()
        self._load_existing()

    # ---------- persistence ----------
    def job_dir(self, job_id: str) -> Path:
        return self.settings.jobs_dir / job_id

    def _load_existing(self) -> None:
        for path in sorted(self.settings.jobs_dir.glob("*/job.json")):
            try:
                job = json.loads(path.read_text())
            except (OSError, ValueError):
                continue
            job_id = job.get("id") or path.parent.name
            if job.get("status") not in TERMINAL_STATUSES:
                # The server restarted while this job was queued or running.
                job["status"] = "failed"
                job["stage"] = "failed"
                job["error"] = "Interrupted by server restart. Please submit the video again."
                job["updated_at"] = _now()
                self._write(job_id, job)
            self._jobs[job_id] = job

    def _write(self, job_id: str, job: dict[str, Any]) -> None:
        directory = self.job_dir(job_id)
        directory.mkdir(parents=True, exist_ok=True)
        tmp = directory / "job.json.tmp"
        tmp.write_text(json.dumps(job, indent=2))
        tmp.replace(directory / "job.json")

    # ---------- public API ----------
    def create(self, job_id: str, record: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            record["id"] = job_id
            record.setdefault("status", "queued")
            record.setdefault("progress", 0)
            record.setdefault("stage", "queued")
            record.setdefault("message", "Waiting in queue")
            record.setdefault("created_at", _now())
            record["updated_at"] = record["created_at"]
            self._jobs[job_id] = record
            self._write(job_id, record)
            return dict(record)

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return json.loads(json.dumps(job)) if job else None

    def update(self, job_id: str, **fields: Any) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            job.update(fields)
            job["updated_at"] = _now()
            self._write(job_id, job)
            return job

    def request_cancel(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job["cancel_requested"] = True

    def cancel_requested(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            return bool(job and job.get("cancel_requested"))

    def delete(self, job_id: str) -> bool:
        with self._lock:
            existed = self._jobs.pop(job_id, None) is not None
        shutil.rmtree(self.job_dir(job_id), ignore_errors=True)
        return existed

    def active_count(self) -> int:
        """Jobs that are queued or currently converting."""
        with self._lock:
            return sum(1 for job in self._jobs.values() if job.get("status") in ACTIVE_STATUSES)

    def cleanup_expired(self) -> int:
        """Delete finished jobs older than the TTL; return how many were removed."""
        cutoff = time.time() - self.settings.job_ttl_s
        removed = 0
        for directory in list(self.settings.jobs_dir.glob("*")):
            if not directory.is_dir():
                continue
            job_file = directory / "job.json"
            if not job_file.is_file():
                shutil.rmtree(directory, ignore_errors=True)
                removed += 1
                continue
            try:
                job = json.loads(job_file.read_text())
            except (OSError, ValueError):
                continue
            if job.get("status") in TERMINAL_STATUSES:
                updated = job.get("updated_at", "")
                try:
                    ts = datetime.fromisoformat(updated).timestamp()
                except ValueError:
                    ts = job_file.stat().st_mtime
                if ts < cutoff:
                    self.delete(job.get("id") or directory.name)
                    removed += 1
        return removed


def run_job(job_id: str, store: JobStore, models: ModelManager) -> None:
    """Worker entry point: converts one job and records real progress."""
    job = store.get(job_id)
    if job is None:
        return
    try:
        style = job["style"]
        if style not in STYLES:
            raise PipelineError(f"Unknown style '{style}'")
        store.update(job_id, status="processing", stage="loading_model", progress=0,
                     message="Loading the anime style model")
        session = models.get(style)
        input_name = session.get_inputs()[0].name

        input_path = Path(job["input"]["path"])
        output_path = store.job_dir(job_id) / "output.mp4"
        store.update(job_id, stage="converting", message="Converting frames to anime")

        last_write = [0.0]

        def on_progress(done: int, total: int) -> None:
            percent = int(done * 100 / total) if total else 0
            percent = min(percent, 99)
            now = time.time()
            # Persist every frame for small clips, at most ~4 writes/sec otherwise.
            if percent != job.get("progress") or now - last_write[0] > 0.25 or done == total:
                last_write[0] = now
                job["progress"] = percent
                store.update(job_id, progress=percent, frames_done=done, total_frames=total)

        stats = convert_video(
            input_path,
            output_path,
            session,
            input_name,
            max_edge=job["max_edge"],
            on_progress=on_progress,
            should_stop=lambda: store.cancel_requested(job_id),
        )
        store.update(job_id, status="done", stage="done", progress=100,
                     message="Anime video is ready", output=stats, output_path=str(output_path),
                     frames_done=stats["frames"], total_frames=stats["expected_frames"])
    except PipelineError as exc:
        if store.cancel_requested(job_id):
            store.update(job_id, status="cancelled", stage="cancelled", message="Cancelled by user",
                         error=None)
        else:
            store.update(job_id, status="failed", stage="failed", message="Conversion failed",
                         error=str(exc))
    except Exception as exc:  # unexpected: still record it for the client
        store.update(job_id, status="failed", stage="failed", message="Conversion failed",
                     error=f"{type(exc).__name__}: {exc}")


class RateLimiter:
    """Tiny in-memory sliding-window limiter (per client IP, per hour)."""

    def __init__(self, limit: int, window_s: float = 3600.0):
        self.limit = max(0, int(limit))
        self.window_s = window_s
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        if self.limit <= 0:
            return True
        now = time.time()
        cutoff = now - self.window_s
        with self._lock:
            hits = [t for t in self._hits.get(key, []) if t > cutoff]
            if len(hits) >= self.limit:
                self._hits[key] = hits
                return False
            hits.append(now)
            self._hits[key] = hits
            # Drop stale keys so the dict cannot grow without bound.
            if len(self._hits) > 1000:
                for k in [k for k, v in self._hits.items() if not v or v[-1] <= cutoff]:
                    self._hits.pop(k, None)
            return True
