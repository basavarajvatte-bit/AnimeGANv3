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

Job ids are 32 hex characters (128 random bits) and act as the capability
token: a job, its status and its output file can only be reached by someone who
was given the id. Requests with a malformed id get 404.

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
| `R2A_MAX_QUEUE` | `10` | Queued + running jobs before new uploads get HTTP 429 |
| `R2A_MAX_JOBS_PER_HOUR` | `20` | Jobs per client IP per hour (HTTP 429 above it) |
| `R2A_ALLOWED_ORIGINS` | `https://basavarajvatte-bit.github.io,http://localhost:8000,http://127.0.0.1:8000,http://localhost:8080,http://127.0.0.1:8080` | Comma-separated CORS origins, or `*` |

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

## Security / resource protection

* Upload type, size (413) and duration (422) are validated before any job starts.
* Admission control: queue cap (`R2A_MAX_QUEUE`, 429) and per-IP hourly limit
  (`R2A_MAX_JOBS_PER_HOUR`, 429). Both are in-memory and per process.
* CORS is limited to the GitHub Pages origin and localhost by default.
* Every job lives in its own folder under `R2A_DATA_DIR/jobs/<id>/`; the client
  never sees a server path (responses strip `input_path`/`output_path`).
* Malformed job ids (anything not 32 hex chars) are rejected before any lookup,
  so no client input ever reaches the filesystem path.
* Aborted uploads are cleaned up; finished jobs are deleted after
  `R2A_JOB_TTL_S`; work files are removed in `finally` even when a job fails.
* There is no login. Anyone with the URL can submit a job (bounded by the
  queue/rate limits above), and anyone with a job id can download that job's
  video until it expires (default 1 hour). Do not run it as a public service
  without adding authentication in front.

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

So the honest answer: no always-on free public host was found for this backend,
and none was deployed (no account/credentials for any of them were available).
Run it yourself (`docker compose up --build`) on a laptop, a Raspberry-Pi-class
box, or a small VPS, and set its URL in `webapp/config.js`.

**No server at all:** the web app can also convert on the phone itself
(`webapp/ondevice.js` — onnxruntime-web + WebCodecs). That is the default when
`API_BASE_URL` is empty and needs no hosting. See `webapp/README.md`.

## Notes / known limits

* The pipeline uses ffmpeg raw-frame pipes instead of OpenCV for frame I/O; the
  model and its preprocessing (`pixel/127.5 - 1.0`, `(out+1)/2*255`) are the
  same as `tools/video2anime.py`.
* Jobs live in memory + on disk under `R2A_DATA_DIR`; they are not shared
  between multiple server processes.
* Output is capped to `R2A_MAX_EDGE` (720p by default) — 1080p inference needs
  more RAM than the test box has.
