"""API, validation and job-store tests (no model inference needed)."""
from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from conftest import make_settings, upload_video


def test_root_lists_endpoints(client):
    body = client.get("/").json()
    assert body["name"] == "Real2Anime Studio API"
    assert "/jobs" in body["endpoints"]


def test_health_reports_models_and_ffmpeg(client):
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["ffmpeg"] and "ffmpeg version" in body["ffmpeg"]
    assert set(body["models"]) == {"hayao", "shinkai"}
    assert body["limits"]["max_edge"] == 256
    assert body["status"] in ("ok", "degraded")


def test_health_is_degraded_without_models(tmp_path):
    settings = make_settings(tmp_path / "data", model_dir=tmp_path / "empty_models")
    with TestClient(create_app(settings)) as client:
        body = client.get("/health").json()
    assert body["status"] == "degraded"
    assert all(m["available"] is False for m in body["models"].values())


def test_styles_lists_both_styles(client):
    body = client.get("/styles").json()
    ids = [s["id"] for s in body["styles"]]
    assert ids == ["hayao", "shinkai"]
    assert all("available" in s and "max_edge" in s for s in body["styles"])


def test_unknown_style_rejected(client, small_video):
    response = upload_video(client, small_video, style="nope")
    assert response.status_code == 422
    assert "Unknown style" in response.json()["detail"]


def test_bad_quality_rejected(client, small_video):
    response = upload_video(client, small_video, quality=999)
    assert response.status_code == 422


def test_text_file_rejected_with_415(client, tmp_path):
    bad = tmp_path / "notes.txt"
    bad.write_text("this is not a video")
    response = client.post(
        "/jobs",
        files={"file": ("notes.txt", bad.read_bytes(), "text/plain")},
        data={"style": "hayao", "quality": 720},
    )
    assert response.status_code == 415


def test_corrupt_mp4_rejected_with_422(client, tmp_path):
    bad = tmp_path / "broken.mp4"
    bad.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"garbage" * 100)
    response = client.post(
        "/jobs",
        files={"file": ("broken.mp4", bad.read_bytes(), "video/mp4")},
        data={"style": "hayao", "quality": 720},
    )
    assert response.status_code == 422


def test_empty_upload_rejected_with_400(client):
    response = client.post(
        "/jobs",
        files={"file": ("empty.mp4", b"", "video/mp4")},
        data={"style": "hayao", "quality": 720},
    )
    assert response.status_code == 400


def test_oversized_upload_rejected_with_413(tmp_path, small_video):
    settings = make_settings(tmp_path / "data", max_upload_mb=0)
    with TestClient(create_app(settings)) as client:
        response = upload_video(client, small_video)
    assert response.status_code == 413
    assert "limit" in response.json()["detail"].lower()


def test_too_long_video_rejected_with_422(tmp_path, sample_video):
    settings = make_settings(tmp_path / "data", max_duration_s=1.0)
    with TestClient(create_app(settings)) as client:
        response = upload_video(client, sample_video)
    assert response.status_code == 422
    assert "limit" in response.json()["detail"].lower()


def test_missing_model_returns_503(tmp_path, small_video):
    settings = make_settings(tmp_path / "data", model_dir=tmp_path / "empty_models")
    with TestClient(create_app(settings)) as client:
        response = upload_video(client, small_video)
    assert response.status_code == 503
    assert "not installed" in response.json()["detail"]


def test_unknown_job_is_404(client):
    assert client.get("/jobs/doesnotexist").status_code == 404
    assert client.get("/jobs/doesnotexist/download").status_code == 404
    assert client.delete("/jobs/doesnotexist").status_code == 404


def test_download_before_finish_is_409(client, tmp_path):
    store = client.app.state.store
    store.create(
        "pendingjob01",
        {
            "style": "hayao",
            "quality": 720,
            "max_edge": 256,
            "input": {"name": "x.mp4", "size_bytes": 1, "path": str(tmp_path / "x.mp4")},
        },
    )
    response = client.get("/jobs/pendingjob01/download")
    assert response.status_code == 409
    assert "not ready" in response.json()["detail"]


def test_job_record_never_leaks_server_paths(client, tmp_path):
    store = client.app.state.store
    store.create(
        "secretpath01",
        {
            "style": "hayao",
            "quality": 720,
            "max_edge": 256,
            "input": {"name": "x.mp4", "size_bytes": 1, "path": "/srv/private/input.mp4"},
            "output_path": "/srv/private/output.mp4",
        },
    )
    body = client.get("/jobs/secretpath01").json()
    assert "output_path" not in body
    assert "path" not in body["input"]
    assert "/srv/private" not in json.dumps(body)


def test_delete_terminal_job_removes_files(client, tmp_path):
    store = client.app.state.store
    store.create("finished001", {"style": "hayao", "quality": 720, "max_edge": 256,
                                "input": {"name": "x.mp4", "size_bytes": 1, "path": "p"}})
    store.update("finished001", status="done")
    job_dir = store.job_dir("finished001")
    assert job_dir.is_dir()
    response = client.delete("/jobs/finished001")
    assert response.status_code == 200
    assert response.json()["deleted"] is True
    assert not job_dir.exists()
    assert client.get("/jobs/finished001").status_code == 404


def test_cancel_requested_for_running_job(client, tmp_path):
    store = client.app.state.store
    store.create("running0001", {"style": "hayao", "quality": 720, "max_edge": 256,
                                "input": {"name": "x.mp4", "size_bytes": 1, "path": "p"}})
    store.update("running0001", status="processing")
    response = client.delete("/jobs/running0001")
    assert response.status_code == 200
    assert response.json()["status"] == "cancelling"
    assert store.cancel_requested("running0001") is True


def test_interrupted_job_is_failed_on_restart(tmp_path):
    """A job left in 'processing' on disk must not look alive after a restart."""
    data_dir = tmp_path / "data"
    job_dir = data_dir / "jobs" / "interrupted1"
    job_dir.mkdir(parents=True)
    (job_dir / "job.json").write_text(json.dumps({
        "id": "interrupted1", "status": "processing", "progress": 40,
        "style": "hayao", "quality": 720, "max_edge": 256,
        "input": {"name": "x.mp4", "size_bytes": 1, "path": str(job_dir / "input.mp4")},
        "created_at": "2027-01-01T00:00:00+00:00", "updated_at": "2027-01-01T00:00:00+00:00",
    }))
    settings = make_settings(data_dir)
    with TestClient(create_app(settings)) as client:
        job = client.get("/jobs/interrupted1").json()
    assert job["status"] == "failed"
    assert "Interrupted" in job["error"]
    assert client is not None


def test_expired_jobs_are_cleaned_up(tmp_path):
    data_dir = tmp_path / "data"
    job_dir = data_dir / "jobs" / "oldjob000001"
    job_dir.mkdir(parents=True)
    (job_dir / "job.json").write_text(json.dumps({
        "id": "oldjob000001", "status": "done", "progress": 100,
        "style": "hayao", "created_at": "2020-01-01T00:00:00+00:00",
        "updated_at": "2020-01-01T00:00:00+00:00",
    }))
    (job_dir / "output.mp4").write_bytes(b"x")
    settings = make_settings(data_dir, job_ttl_s=60)
    with TestClient(create_app(settings)) as client:
        removed = client.app.state.store.cleanup_expired()
        assert removed == 1
        assert not job_dir.exists()
        assert client.get("/jobs/oldjob000001").status_code == 404


def test_cors_allows_pages_origin(client):
    response = client.options(
        "/jobs",
        headers={
            "Origin": "https://basavarajvatte-bit.github.io",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") in ("*", "https://basavarajvatte-bit.github.io")
