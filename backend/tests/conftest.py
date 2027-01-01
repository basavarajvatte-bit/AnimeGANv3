"""Shared fixtures for the Real2Anime backend tests.

Model files are looked up in $R2A_MODEL_DIR (default: backend/models). Run
`python scripts/download_models.py` first — tests that need a model skip
cleanly when it is absent.
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BACKEND_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_ROOT))

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from app.models import STYLES, sha256_of  # noqa: E402


def model_dir() -> Path:
    import os

    return Path(os.environ.get("R2A_MODEL_DIR", str(BACKEND_ROOT / "models")))


def model_available(style: str) -> bool:
    path = model_dir() / STYLES[style]["model_file"]
    return path.is_file() and sha256_of(path) == STYLES[style]["sha256"]


requires_hayao = pytest.mark.skipif(
    not model_available("hayao"), reason="Hayao ONNX model not downloaded"
)
requires_shinkai = pytest.mark.skipif(
    not model_available("shinkai"), reason="Shinkai ONNX model not downloaded"
)


def make_video(path: Path, *, width=320, height=240, seconds=2.0, fps=12, audio=True, codec="mp4"):
    """Synthetic test video built with ffmpeg's lavfi sources."""
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", f"testsrc2=size={width}x{height}:rate={fps}:duration={seconds}",
    ]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=44100:duration={seconds}"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", "-crf", "20"]
    if audio:
        cmd += ["-c:a", "aac", "-b:a", "96k", "-shortest"]
    cmd += [str(path)]
    subprocess.run(cmd, check=True, timeout=180)
    return path


@pytest.fixture(scope="session")
def small_video(tmp_path_factory) -> Path:
    """1 second, 160x120, 8 fps clip — fast end-to-end material."""
    return make_video(tmp_path_factory.mktemp("media") / "small.mp4", width=160, height=120,
                      seconds=1.0, fps=8)


@pytest.fixture(scope="session")
def sample_video(tmp_path_factory) -> Path:
    """2 seconds, 320x240, 12 fps with AAC audio."""
    return make_video(tmp_path_factory.mktemp("media") / "sample.mp4")


@pytest.fixture(scope="session")
def silent_video(tmp_path_factory) -> Path:
    return make_video(tmp_path_factory.mktemp("media") / "silent.mp4", width=160, height=120,
                      seconds=1.0, fps=8, audio=False)


def jid(n: int) -> str:
    """A well-formed job id (32 hex chars) for tests that write records directly."""
    return format(n, "032x")


def make_settings(data_dir: Path, **overrides) -> Settings:
    values = dict(
        model_dir=model_dir(),
        data_dir=data_dir,
        max_upload_mb=50,
        max_duration_s=30.0,
        max_edge=256,
        job_ttl_s=3600,
        workers=1,
    )
    values.update(overrides)
    return Settings(**values)


@pytest.fixture
def settings(tmp_path) -> Settings:
    return make_settings(tmp_path / "data")


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def wait_for_job(client: TestClient, job_id: str, timeout: float = 240.0, stop_on=("done", "failed", "cancelled")):
    """Poll the job endpoint like the frontend does; returns the final job."""
    deadline = time.time() + timeout
    seen_progress = []
    last = None
    while time.time() < deadline:
        response = client.get(f"/jobs/{job_id}")
        assert response.status_code == 200, response.text
        last = response.json()
        seen_progress.append(last["progress"])
        if last["status"] in stop_on:
            return last, seen_progress
        time.sleep(0.25)
    raise AssertionError(f"job {job_id} did not finish in {timeout}s: {last}")


def upload_video(client: TestClient, path: Path, **data):
    payload = {"style": "hayao", "quality": 720}
    payload.update(data)
    with open(path, "rb") as fh:
        return client.post("/jobs", files={"file": (path.name, fh, "video/mp4")}, data=payload)
