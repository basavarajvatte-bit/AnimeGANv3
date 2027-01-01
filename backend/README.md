# Real2Anime Studio — Conversion Backend

FastAPI service that turns a real video into an anime video with the official
**AnimeGANv3** ONNX generator (Hayao / Shinkai styles), then muxes the original
audio back without re-encoding it.

```
video upload ──► ffmpeg decode (raw RGB frames over a pipe)
             ──► AnimeGANv3 ONNX generator (ONNX Runtime, CPU)
             ──► ffmpeg encode (libx264, yuv420p, +faststart)
             ──► ffmpeg mux: original audio stream-copied (-c:a copy)
             ──► MP4 download
```

Progress reported by `GET /jobs/{id}` is the real frame counter
(`frames_done / total_frames`), never a timer.

## API

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | Service status, ffmpeg version, model availability, limits |
| GET | `/styles` | Available styles and whether their model is installed |
| POST | `/jobs` | `multipart/form-data`: `file`, `style` (`hayao`/`shinkai`), `quality` (`720`/`1080`) → `202` with the job record |
| GET | `/jobs/{job_id}` | Status, real progress %, frames done, output stats |
| GET | `/jobs/{job_id}/download` | The finished MP4 (409 until the job is done) |
| DELETE | `/jobs/{job_id}` | Cancel a running job, or delete a finished one |

Interactive docs: `/docs` (Swagger UI) while the server is running.

Job record fields: `id`, `status` (`queued` → `processing` → `done` / `failed` /
`cancelled`), `progress` (0–100), `stage`, `frames_done`, `total_frames`,
`style`, `style_name`, `quality`, `max_edge`, `input{width,height,fps,duration_s,has_audio}`,
`output{input,output,frames,audio_mode,timings_s,processing_fps}`, `error`.

## Quick start (local)

```bash
cd backend
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python scripts/download_models.py          # official v1.1.0 ONNX weights, ~4 MB each
python scripts/make_sample.py /tmp/sample.mp4
uvicorn app.main:app --host 0.0.0.0 --port 8000
# open http://localhost:8000/docs
```

Requirements: Python 3.12, `ffmpeg` on PATH, ~500 MB RAM for 720p.

## Run with Docker (recommended for self-hosting)

```bash
cd backend
docker compose up --build -d        # http://localhost:8000
```

The image installs ffmpeg, pip deps, and downloads both ONNX models at build
time. `docker compose logs -f` shows requests; `GET /health` is the healthcheck.

## Configuration (environment variables)

| Variable | Default | Meaning |
| --- | --- | --- |
| `R2A_MODEL_DIR` | `backend/models` | Where the `.onnx` files live |
| `R2A_DATA_DIR` | `backend/data` | Job folders (input, `job.json`, `output.mp4`) |
| `R2A_MAX_UPLOAD_MB` | `200` | Upload size limit (HTTP 413 above it) |
| `R2A_MAX_DURATION_S` | `60` | Video length limit (HTTP 422 above it) |
| `R2A_MAX_EDGE` | `720` | Longest edge of the inference resolution; `quality=1080` is clamped to this |
| `R2A_JOB_TTL_S` | `3600` | Finished jobs and their files are deleted after this |
| `R2A_WORKERS` | `1` | Jobs converted in parallel (1 is right for 1 CPU core) |
| `R2A_ALLOWED_ORIGINS` | `*` | Comma-separated CORS origins, or `*` |

## Models

Official **AnimeGANv3 v1.1.0** release assets from
`TachibanaYoshino/AnimeGANv3` (non-commercial use under the author's licence):

| Style | File | SHA-256 |
| --- | --- | --- |
| hayao | `AnimeGANv3_Hayao_36.onnx` | `95ba7b219073fd5b12f569bc38056ffd3019cf4caf15b1feb9f73d1286c9f69d` |
| shinkai | `AnimeGANv3_Shinkai_37.onnx` | `8dc4d789c44db472447806583c56809e155280225b991bd79f9e2cb20793dcb9` |

`scripts/download_models.py` downloads them and verifies the SHA-256; the server
refuses to use a model whose hash does not match, and `/health` reports it as
unavailable. Weights are **not** committed to git.

The checkpoints that ship in the upstream repo (`checkpoint/*/checkpoint`) are
only 100-byte TensorFlow checkpoint pointers — there are no weights in git, so
the ONNX release assets are the only runnable models.

## Tests

```bash
cd backend
R2A_MODEL_DIR=$PWD/models python -m pytest tests -v
```

* `tests/test_api.py` — health, styles, validation (415/400/413/422/503/404/409),
  path leakage, delete/cancel, restart recovery, TTL cleanup, CORS.
* `tests/test_pipeline.py` — real end-to-end conversions: progress moves and is
  monotonic, output is H.264 MP4, anime transformation is measurable, audio is
  bit-identical (`-c:a copy`), durations stay in sync, silent input, WEBM/Opus
  fallback to AAC, job cancel.

The pipeline tests skip cleanly when the ONNX models are not downloaded.

## Benchmark

```bash
python scripts/benchmark.py --input clip.mp4 --style hayao --max-edge 480 --out bench.mp4
```

Measured on this 1 vCPU / 1.6 GB sandbox (CPU only, ONNX Runtime 1.32):

| Setting | Frame time | Throughput | Peak RSS |
| --- | --- | --- | --- |
| 264×480 (portrait clip) | 0.39 s | 2.58 fps | 269 MB |
| 400×720 (portrait clip) | 0.99 s | 1.02 fps | 485 MB |
| 1280×720 single frame | 3.4 s | — | — |
| 1920×1080 single frame | — | — | **fails** (OOM in 1.6 GB) |

Model load: 0.04 s (4 MB ONNX). Audio mux (stream copy): 0.06 s. Practical
limit on 1 CPU core: about 10–15 seconds of 30 fps footage at 480p per minute
of processing; a 60 s 720p clip would take hours, so keep clips short
(2–5 s) unless you run it on a faster machine.

## Hosting notes (what is actually free in January 2027)

* **GitHub Pages** — static frontend only; it cannot run this service.
* **Hugging Face Spaces** — CPU Basic hardware (2 vCPU / 16 GB) is listed as
  free, but creating a Docker or Gradio Space on it now requires a paid plan
  (PRO); only *Static* Spaces are free for everyone.
* **Render free web service** — 512 MB RAM, 0.1 CPU, spins down after 15 minutes
  idle (about a minute to wake), 750 instance hours per month, ephemeral disk.
  Our 720p run peaked at ~485 MB RSS, so the free tier is borderline; 480p
  (269 MB) fits. Not tested on Render.
* **No always-on free GPU inference** was verified anywhere; do not assume it.

So the honest answer: run the backend yourself (`docker compose up --build`) on
a laptop, a Raspberry-Pi-class box, or a small VPS, and point the web app at its
URL from the page's **Conversion server** box. If you later deploy it publicly,
put `R2A_ALLOWED_ORIGINS=https://basavarajvatte-bit.github.io` and use HTTPS.

## Notes / known limits

* The pipeline uses ffmpeg raw-frame pipes instead of OpenCV for frame I/O; the
  model and its preprocessing (`pixel/127.5 - 1.0`, `(out+1)/2*255`) are the
  same as `tools/video2anime.py`.
* Jobs live in memory + on disk under `R2A_DATA_DIR`; they are not shared
  between multiple server processes.
* Output is capped to `R2A_MAX_EDGE` (720p by default) — 1080p inference needs
  more RAM than the test box has.
