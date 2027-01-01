"""Runtime configuration for the Real2Anime Studio backend.

Everything is read from environment variables so the same image can run on a
laptop, in Docker, or on a free hosting tier without code changes.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parent.parent


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


@dataclass
class Settings:
    """All tunable limits in one place."""

    model_dir: Path = field(default_factory=lambda: BACKEND_ROOT / "models")
    data_dir: Path = field(default_factory=lambda: BACKEND_ROOT / "data")
    # Upload limits
    max_upload_mb: int = 200
    max_duration_s: float = 60.0
    # Inference resolution cap (longest edge, pixels). The UI offers 720/1080
    # but the server never runs the model above this value on CPU.
    max_edge: int = 720
    # Job retention
    job_ttl_s: int = 3600
    # Worker threads running inference (keep 1 on a single-core box)
    workers: int = 1
    # CORS: comma separated origins, "*" allows any (GitHub Pages frontend)
    allowed_origins: str = "*"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            model_dir=Path(os.environ.get("R2A_MODEL_DIR", str(BACKEND_ROOT / "models"))),
            data_dir=Path(os.environ.get("R2A_DATA_DIR", str(BACKEND_ROOT / "data"))),
            max_upload_mb=_env_int("R2A_MAX_UPLOAD_MB", 200),
            max_duration_s=_env_float("R2A_MAX_DURATION_S", 60.0),
            max_edge=_env_int("R2A_MAX_EDGE", 720),
            job_ttl_s=_env_int("R2A_JOB_TTL_S", 3600),
            workers=max(1, _env_int("R2A_WORKERS", 1)),
            allowed_origins=os.environ.get("R2A_ALLOWED_ORIGINS", "*"),
        )

    @property
    def jobs_dir(self) -> Path:
        return self.data_dir / "jobs"

    @property
    def origin_list(self) -> list[str]:
        if self.allowed_origins.strip() == "*":
            return ["*"]
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    def ensure_dirs(self) -> None:
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
