"""End-to-end conversion tests: real AnimeGANv3 inference, MP4 output, audio."""
from __future__ import annotations

import subprocess
import time
from pathlib import Path

import numpy as np
from PIL import Image

from app.media import probe
from conftest import make_video, requires_hayao, requires_shinkai, upload_video, wait_for_job


def _frame_png(video: Path, index: int, out: Path) -> np.ndarray:
    """Extract one decoded frame as an RGB numpy array."""
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(video), "-vf",
         f"select=eq(n\\,{index})", "-fps_mode", "passthrough", "-frames:v", "1", str(out)],
        check=True, timeout=120,
    )
    return np.asarray(Image.open(out).convert("RGB"), dtype=np.float32)


def _audio_md5(video: Path) -> str:
    out = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(video), "-map", "0:a", "-f", "md5", "-"],
        capture_output=True, text=True, check=True, timeout=120,
    ).stdout.strip()
    return out.split("=")[-1]


def _decodes_cleanly(video: Path) -> bool:
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(video), "-f", "null", "-"],
        capture_output=True, text=True, timeout=300,
    )
    return proc.returncode == 0 and proc.stderr.strip() == ""


@requires_hayao
def test_end_to_end_conversion_progress_and_download(client, sample_video, tmp_path):
    response = upload_video(client, sample_video)
    assert response.status_code == 202, response.text
    job = response.json()
    assert job["status"] in ("queued", "processing")
    assert job["progress"] == 0
    job_id = job["id"]

    final, seen = wait_for_job(client, job_id)
    assert final["status"] == "done", final.get("error")
    assert final["progress"] == 100
    assert final["frames_done"] == final["total_frames"] == 24
    # Progress is real: it moves through intermediate values and never goes back.
    assert seen == sorted(seen)
    assert any(0 < p < 100 for p in seen), seen

    output = final["output"]
    assert output["output"]["video_codec"] == "h264"
    assert output["output"]["width"] == 256 and output["output"]["height"] == 192  # max_edge 256
    assert output["audio_mode"] == "copy"
    assert output["processing_fps"] > 0
    assert output["timings_s"]["inference"] > 0

    download = client.get(f"/jobs/{job_id}/download")
    assert download.status_code == 200
    assert download.headers["content-type"] == "video/mp4"
    assert "real2anime_hayao.mp4" in download.headers["content-disposition"]
    out_file = tmp_path / "out.mp4"
    out_file.write_bytes(download.content)
    assert b"ftyp" in download.content[:64]
    assert _decodes_cleanly(out_file)
    info = probe(out_file)
    assert info["video_codec"] == "h264" and info["has_audio"] and info["audio_codec"] == "aac"


@requires_hayao
def test_anime_transformation_is_visible(client, small_video, tmp_path):
    """Output frames must differ substantially from the input frames."""
    response = upload_video(client, small_video)
    assert response.status_code == 202
    final, _ = wait_for_job(client, response.json()["id"])
    assert final["status"] == "done", final.get("error")
    out_file = tmp_path / "anime.mp4"
    out_file.write_bytes(client.get(f"/jobs/{final['id']}/download").content)

    original = _frame_png(small_video, 4, tmp_path / "in.png")
    anime = _frame_png(out_file, 4, tmp_path / "out.png")
    assert original.shape == anime.shape
    diff = float(np.abs(original - anime).mean())
    assert diff > 8.0, f"output looks unchanged (mean abs diff {diff:.2f})"
    # Not just a brightness shift: the frame must not be identical anywhere near.
    assert not np.array_equal(original, anime)


@requires_hayao
def test_audio_is_preserved_bit_exact(client, sample_video, tmp_path):
    """The AAC track is stream-copied, so decoded samples must be identical."""
    response = upload_video(client, sample_video)
    final, _ = wait_for_job(client, response.json()["id"])
    assert final["status"] == "done", final.get("error")
    assert final["output"]["audio_mode"] == "copy"
    out_file = tmp_path / "anime.mp4"
    out_file.write_bytes(client.get(f"/jobs/{final['id']}/download").content)
    assert _audio_md5(out_file) == _audio_md5(sample_video)


@requires_hayao
def test_audio_video_durations_stay_in_sync(client, sample_video, tmp_path):
    response = upload_video(client, sample_video)
    final, _ = wait_for_job(client, response.json()["id"])
    assert final["status"] == "done", final.get("error")
    out_file = tmp_path / "anime.mp4"
    out_file.write_bytes(client.get(f"/jobs/{final['id']}/download").content)
    in_info, out_info = probe(sample_video), probe(out_file)
    assert abs(out_info["duration_s"] - in_info["duration_s"]) <= 0.15
    assert out_info["fps"] == in_info["fps"]
    assert out_info["has_audio"]


@requires_hayao
def test_silent_video_outputs_without_audio(client, silent_video, tmp_path):
    response = upload_video(client, silent_video)
    final, _ = wait_for_job(client, response.json()["id"])
    assert final["status"] == "done", final.get("error")
    assert final["output"]["audio_mode"] == "none"
    out_file = tmp_path / "anime.mp4"
    out_file.write_bytes(client.get(f"/jobs/{final['id']}/download").content)
    assert probe(out_file)["has_audio"] is False


@requires_shinkai
def test_shinkai_style_conversion(client, small_video, tmp_path):
    response = upload_video(client, small_video, style="shinkai")
    assert response.status_code == 202, response.text
    final, _ = wait_for_job(client, response.json()["id"])
    assert final["status"] == "done", final.get("error")
    assert final["style"] == "shinkai"
    download = client.get(f"/jobs/{final['id']}/download")
    assert download.status_code == 200
    assert b"ftyp" in download.content[:64]


@requires_hayao
def test_non_mp4_audio_falls_back_to_aac(client, tmp_path):
    """WEBM/Opus audio cannot be stream-copied into MP4: it must be re-encoded."""
    encoders = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    if "libopus" not in encoders:
        import pytest

        pytest.skip("ffmpeg build has no libopus encoder")
    source = tmp_path / "clip.webm"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error",
         "-f", "lavfi", "-i", "testsrc2=size=160x120:rate=8:duration=1",
         "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1",
         "-c:v", "libvpx", "-b:v", "300k", "-c:a", "libopus", "-b:a", "64k", "-shortest",
         str(source)],
        check=True, timeout=180,
    )
    with open(source, "rb") as fh:
        response = client.post(
            "/jobs",
            files={"file": ("clip.webm", fh, "video/webm")},
            data={"style": "hayao", "quality": 720},
        )
    assert response.status_code == 202, response.text
    final, _ = wait_for_job(client, response.json()["id"])
    assert final["status"] == "done", final.get("error")
    assert final["output"]["audio_mode"] == "aac"
    out_file = tmp_path / "anime.mp4"
    out_file.write_bytes(client.get(f"/jobs/{final['id']}/download").content)
    info = probe(out_file)
    assert info["has_audio"] and info["audio_codec"] == "aac"
    assert _decodes_cleanly(out_file)


@requires_hayao
def test_cancelling_a_running_job(client, tmp_path):
    long_clip = make_video(tmp_path / "long.mp4", width=320, height=240, seconds=4.0, fps=12)
    response = upload_video(client, long_clip)
    assert response.status_code == 202
    job_id = response.json()["id"]
    time.sleep(0.5)
    delete = client.delete(f"/jobs/{job_id}")
    assert delete.status_code == 200
    final, _ = wait_for_job(client, job_id, timeout=120)
    assert final["status"] == "cancelled", final
    assert client.get(f"/jobs/{job_id}/download").status_code == 409
