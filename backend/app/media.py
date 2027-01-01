"""Thin ffmpeg/ffprobe helpers (no OpenCV, no PIL needed)."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_VIDEO_RE = re.compile(r"Stream #\d+:\d+.*Video:\s*([a-zA-Z0-9_]+).*?(\d{2,5})x(\d{2,5})")
_FPS_RE = re.compile(r"(\d+(?:\.\d+)?)\s*fps")
_AUDIO_RE = re.compile(r"Stream #\d+:\d+.*Audio:\s*([a-zA-Z0-9_]+)")


class MediaError(Exception):
    """Raised when ffmpeg cannot read a file as video."""


def ffmpeg_version() -> str | None:
    try:
        out = subprocess.run(
            ["ffmpeg", "-version"], capture_output=True, text=True, timeout=20
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    first = out.splitlines()[0] if out else ""
    return first.strip() or None


def probe(path: str | Path) -> dict:
    """Return basic stream info for a video file, parsed from ffmpeg's banner."""
    path = Path(path)
    if not path.is_file():
        raise MediaError("file does not exist")
    try:
        proc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-nostdin", "-i", str(path)],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as exc:  # pragma: no cover
        raise MediaError(f"ffmpeg could not be started: {exc}") from exc
    text = proc.stderr

    video_line = None
    audio_codec = None
    for line in text.splitlines():
        if "Video:" in line and "Stream #" in line and video_line is None:
            video_line = line
        if "Audio:" in line and "Stream #" in line and audio_codec is None:
            match = _AUDIO_RE.search(line)
            if match:
                audio_codec = match.group(1)

    if video_line is None:
        raise MediaError("no video stream found (not a readable video file)")

    video_match = _VIDEO_RE.search(video_line)
    if not video_match:
        raise MediaError("could not read video resolution")

    duration = None
    duration_match = _DURATION_RE.search(text)
    if duration_match:
        hours, minutes, seconds = duration_match.groups()
        duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)

    fps_match = _FPS_RE.search(video_line)
    fps = float(fps_match.group(1)) if fps_match else 0.0
    if fps <= 0:
        fps = 30.0

    return {
        "duration_s": round(duration, 3) if duration else None,
        "width": int(video_match.group(2)),
        "height": int(video_match.group(3)),
        "fps": fps,
        "video_codec": video_match.group(1),
        "has_audio": audio_codec is not None,
        "audio_codec": audio_codec,
    }
