"""AnimeGANv3 style registry and ONNX session cache."""
from __future__ import annotations

import hashlib
import threading
import time
from pathlib import Path
from typing import Any

import onnxruntime as ort

# Official AnimeGANv3 v1.1.0 release assets (TachibanaYoshino/AnimeGANv3).
# The weights are NOT committed to this repository: see scripts/download_models.py.
_RELEASE = "https://github.com/TachibanaYoshino/AnimeGANv3/releases/download/v1.1.0"

STYLES: dict[str, dict[str, Any]] = {
    "hayao": {
        "id": "hayao",
        "name": "Dreamy Anime",
        "description": "Hayao-inspired look",
        "model_file": "AnimeGANv3_Hayao_36.onnx",
        "sha256": "95ba7b219073fd5b12f569bc38056ffd3019cf4caf15b1feb9f73d1286c9f69d",
        "download_url": f"{_RELEASE}/AnimeGANv3_Hayao_36.onnx",
    },
    "shinkai": {
        "id": "shinkai",
        "name": "Vivid Anime",
        "description": "Shinkai-inspired look",
        "model_file": "AnimeGANv3_Shinkai_37.onnx",
        "sha256": "8dc4d789c44db472447806583c56809e155280225b991bd79f9e2cb20793dcb9",
        "download_url": f"{_RELEASE}/AnimeGANv3_Shinkai_37.onnx",
    },
}


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


class ModelManager:
    """Loads and caches one ONNX session per style (thread-safe)."""

    def __init__(self, model_dir: Path):
        self.model_dir = Path(model_dir)
        self._sessions: dict[str, ort.InferenceSession] = {}
        self._load_seconds: dict[str, float] = {}
        self._lock = threading.Lock()

    def model_path(self, style: str) -> Path:
        return self.model_dir / STYLES[style]["model_file"]

    def available(self, style: str) -> bool:
        path = self.model_path(style)
        if not path.is_file():
            return False
        expected = STYLES[style]["sha256"]
        try:
            return sha256_of(path) == expected
        except OSError:
            return False

    def status(self) -> dict[str, Any]:
        out = {}
        for style_id in STYLES:
            path = self.model_path(style_id)
            ok = self.available(style_id)
            out[style_id] = {
                "available": ok,
                "file": path.name,
                "size_bytes": path.stat().st_size if path.is_file() else None,
                "loaded": style_id in self._sessions,
                "load_seconds": self._load_seconds.get(style_id),
            }
        return out

    def get(self, style: str) -> ort.InferenceSession:
        if style not in STYLES:
            raise KeyError(style)
        with self._lock:
            session = self._sessions.get(style)
            if session is not None:
                return session
            path = self.model_path(style)
            if not self.available(style):
                raise FileNotFoundError(
                    f"Model for style '{style}' is missing or corrupt at {path}. "
                    "Run scripts/download_models.py or set R2A_MODEL_DIR."
                )
            started = time.perf_counter()
            session = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
            self._load_seconds[style] = round(time.perf_counter() - started, 3)
            self._sessions[style] = session
            return session

    def input_name(self, style: str) -> str:
        return self.get(style).get_inputs()[0].name
