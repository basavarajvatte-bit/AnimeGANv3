"""Real AnimeGANv3 video conversion pipeline.

Frames are decoded by ffmpeg as raw RGB24 through a pipe, pushed through the
official AnimeGANv3 ONNX generator (same preprocessing as tools/video2anime.py:
pixel/127.5 - 1.0, and (out + 1)/2 * 255 on the way out), and encoded back to
H.264. The original audio stream is then muxed in with a stream copy, so it is
never re-encoded when the container allows it.
"""
from __future__ import annotations

import subprocess
import tempfile
import time
from pathlib import Path
from typing import Callable

import numpy as np

from .media import MediaError, probe

ProgressCb = Callable[[int, int], None]
StopCb = Callable[[], bool]

# Containers that can take these audio codecs as-is inside MP4.
_MP4_COPYABLE_AUDIO = {"aac", "mp3", "alac", "ac3", "eac3"}


class PipelineError(Exception):
    """Raised when a conversion cannot be completed."""


def compute_target(width: int, height: int, max_edge: int) -> tuple[int, int]:
    """Scale so the longest edge is <= max_edge and both sides are multiples of 8."""
    scale = min(1.0, max_edge / max(width, height))
    tw = int(round(width * scale))
    th = int(round(height * scale))
    tw = max(8, tw - (tw % 8))
    th = max(8, th - (th % 8))
    return tw, th


def _tail(path: Path) -> str:
    try:
        return path.read_text(errors="replace")[-600:].strip()
    except OSError:
        return ""


def convert_video(
    input_path: str | Path,
    output_path: str | Path,
    session,
    input_name: str,
    *,
    max_edge: int = 720,
    on_progress: ProgressCb | None = None,
    should_stop: StopCb | None = None,
) -> dict:
    """Run the full pipeline and return measurement stats.

    Raises PipelineError on any failure; partial files are removed by the caller.
    """
    input_path = Path(input_path)
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    started = time.perf_counter()
    try:
        info = probe(input_path)
    except MediaError as exc:
        raise PipelineError(f"Input video could not be read: {exc}") from exc

    if not info["duration_s"]:
        raise PipelineError("Input video has no readable duration")

    fps = float(info["fps"])
    total_frames = max(1, int(round(info["duration_s"] * fps)))
    tw, th = compute_target(info["width"], info["height"], max_edge)

    work_dir = Path(tempfile.mkdtemp(prefix="r2a_", dir=str(output_path.parent)))
    video_only = work_dir / "video_only.mp4"
    dec_err = work_dir / "decoder.log"
    enc_err = work_dir / "encoder.log"

    decoder = encoder = None
    frames_done = 0
    inference_seconds = 0.0
    try:
        with open(dec_err, "wb") as de, open(enc_err, "wb") as ee:
            decoder = subprocess.Popen(
                [
                    "ffmpeg", "-v", "error", "-nostdin", "-i", str(input_path),
                    "-vf", f"scale={tw}:{th}:flags=bicubic",
                    "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1",
                ],
                stdout=subprocess.PIPE,
                stderr=de,
                stdin=subprocess.DEVNULL,
            )
            encoder = subprocess.Popen(
                [
                    "ffmpeg", "-y", "-v", "error", "-nostdin",
                    "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{tw}x{th}",
                    "-r", f"{fps:.3f}", "-i", "pipe:0",
                    "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                    "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                    str(video_only),
                ],
                stdin=subprocess.PIPE,
                stderr=ee,
            )
            frame_bytes = tw * th * 3
            assert decoder.stdout is not None and encoder.stdin is not None

            while True:
                if should_stop is not None and should_stop():
                    raise PipelineError("Job was cancelled")
                buf = decoder.stdout.read(frame_bytes)
                if len(buf) < frame_bytes:
                    break
                frame = (
                    np.frombuffer(buf, np.uint8).reshape(1, th, tw, 3).astype(np.float32)
                    / 127.5
                    - 1.0
                )
                t0 = time.perf_counter()
                result = session.run(None, {input_name: frame})[0]
                inference_seconds += time.perf_counter() - t0
                out = (np.asarray(result, dtype=np.float32).squeeze(0) + 1.0) * 127.5
                np.clip(out, 0, 255, out=out)
                encoder.stdin.write(out.astype(np.uint8).tobytes())
                frames_done += 1
                if on_progress is not None:
                    on_progress(frames_done, total_frames)

            encoder.stdin.close()
            enc_code = encoder.wait(timeout=600)
            dec_code = decoder.wait(timeout=600)

        if dec_code != 0:
            raise PipelineError(f"ffmpeg could not decode the video: {_tail(dec_err)}")
        if enc_code != 0:
            raise PipelineError(f"ffmpeg could not encode the video: {_tail(enc_err)}")
        if frames_done == 0:
            raise PipelineError("No frames were decoded from the input video")
        if not video_only.is_file() or video_only.stat().st_size == 0:
            raise PipelineError("Encoder produced no output")

        video_seconds = time.perf_counter() - started

        # ---- audio -----------------------------------------------------
        mux_started = time.perf_counter()
        audio_mode = "none"
        if info["has_audio"]:
            audio_mode = _mux_audio(input_path, video_only, output_path, info)
        else:
            _move(video_only, output_path)
        mux_seconds = time.perf_counter() - mux_started

        try:
            out_info = probe(output_path)
        except MediaError as exc:
            raise PipelineError(f"Output video is unreadable: {exc}") from exc

        total_seconds = time.perf_counter() - started
        return {
            "input": {
                "width": info["width"],
                "height": info["height"],
                "fps": round(fps, 3),
                "duration_s": info["duration_s"],
                "has_audio": info["has_audio"],
                "audio_codec": info["audio_codec"],
            },
            "output": {
                "width": out_info["width"],
                "height": out_info["height"],
                "fps": round(out_info["fps"], 3),
                "duration_s": out_info["duration_s"],
                "video_codec": out_info["video_codec"],
                "has_audio": out_info["has_audio"],
                "audio_codec": out_info["audio_codec"],
                "size_bytes": output_path.stat().st_size,
            },
            "frames": frames_done,
            "expected_frames": total_frames,
            "audio_mode": audio_mode,
            "timings_s": {
                "video_pipeline": round(video_seconds, 2),
                "inference": round(inference_seconds, 2),
                "audio_mux": round(mux_seconds, 3),
                "total": round(total_seconds, 2),
            },
            "processing_fps": round(frames_done / total_seconds, 2) if total_seconds else None,
        }
    finally:
        for proc in (decoder, encoder):
            if proc is not None and proc.poll() is None:
                proc.kill()
        _rmtree(work_dir)


def _move(src: Path, dst: Path) -> None:
    src.replace(dst)


def _rmtree(path: Path) -> None:
    import shutil

    shutil.rmtree(path, ignore_errors=True)


def _mux_audio(input_path: Path, video_only: Path, output_path: Path, info: dict) -> str:
    """Attach the original audio track. Stream copy first, AAC fallback."""
    attempts: list[tuple[str, list[str]]] = []
    if (info.get("audio_codec") or "").lower() in _MP4_COPYABLE_AUDIO:
        attempts.append(
            (
                "copy",
                [
                    "ffmpeg", "-y", "-v", "error", "-nostdin",
                    "-i", str(video_only), "-i", str(input_path),
                    "-map", "0:v:0", "-map", "1:a:0",
                    "-c:v", "copy", "-c:a", "copy",
                    "-movflags", "+faststart", "-shortest", str(output_path),
                ],
            )
        )
    attempts.append(
        (
            "aac",
            [
                "ffmpeg", "-y", "-v", "error", "-nostdin",
                "-i", str(video_only), "-i", str(input_path),
                "-map", "0:v:0", "-map", "1:a:0",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "160k",
                "-movflags", "+faststart", "-shortest", str(output_path),
            ],
        )
    )
    errors = []
    for mode, cmd in attempts:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        if proc.returncode == 0 and output_path.is_file() and output_path.stat().st_size > 0:
            return mode
        errors.append(f"{mode}: {proc.stderr.strip()[-300:]}")
    # Never return a silent video by accident: surface the failure instead.
    raise PipelineError("Could not attach the original audio track: " + " | ".join(errors))
