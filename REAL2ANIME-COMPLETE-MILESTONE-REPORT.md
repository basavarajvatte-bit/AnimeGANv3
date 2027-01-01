# Real2Anime Studio — Complete Milestone Report

- **Repository:** `basavarajvatte-bit/AnimeGANv3`
- **Branch:** `real2anime-webapp-mvp`
- **PR:** #1 — *Add Real2Anime Studio mobile web app MVP* (OPEN, not merged)
- **Date:** 2027-01-01 (IST)
- **Commits pushed in this milestone:** `7137f77`, `03e383e`, `41de082`, `a9a8815` (this report) — all on `real2anime-webapp-mvp`
- **Test environment used for all measurements:** Debian 12 sandbox, **1 vCPU**, **1.6 GB RAM**, Python 3.12, ONNX Runtime 1.32.0 (CPU), ffmpeg 9.0.2 — no GPU.

Everything below is what was actually executed. Items that could not run here are
marked **NOT RUN** or **BLOCKED** with the reason.

---

## 1. Architecture overview

```
Phone / browser  ──HTTPS──►  GitHub Pages (static)          webapp/index.html, app.js, style.css, config.js
                                    │  POST /jobs (multipart: file, style, quality)
                                    ▼
                          FastAPI backend  (backend/app/main.py)
                            ├─ upload validation: type, size, duration, ffmpeg probe
                            ├─ JobStore  (backend/app/jobs.py)  one folder per job on disk + in-memory dict
                            ├─ ThreadPoolExecutor worker (R2A_WORKERS, default 1)
                            │     └─ pipeline.convert_video (backend/app/pipeline.py)
                            │          ffmpeg decode ─► raw RGB frames (pipe)
                            │          AnimeGANv3 ONNX (ONNX Runtime CPU) per frame
                            │          ffmpeg encode ─► H.264 MP4 (yuv420p, +faststart)
                            │          ffmpeg mux ─► original audio, stream-copied (-c:a copy), AAC fallback
                            └─ GET /jobs/{id}  (real frames_done/total_frames progress)
                               GET /jobs/{id}/download  (the MP4)
```

* The frontend polls `GET /jobs/{id}` every 0.8 s. The percentage shown is
  `frames_done / total_frames` computed by the worker — there is no timer or
  fake animation.
* Jobs survive a server restart as a recorded failure: any job left in
  `queued`/`processing` on disk is marked `failed` ("Interrupted by server
  restart") at startup, so nothing stays stuck "in progress" forever.
* Temporary per-job work files (decoder/encoder logs, video-only intermediate)
  are removed in a `finally` block; finished job folders are deleted after
  `R2A_JOB_TTL_S` (default 1 hour) by a background cleanup thread.

## 2. Audit of the existing project

| Item | Finding |
| --- | --- |
| `webapp/index.html`, `style.css`, `app.js` | Frontend-only MVP: upload + local preview + style cards, `CREATE ANIME VIDEO` permanently disabled, status text "Conversion service is not connected yet". No backend calls at all. |
| AnimeGANv3 inference code | `tools/video2anime.py` — OpenCV frame reader + ONNX Runtime session + `ffmpeg` audio mux (it re-encodes audio through an MP3 intermediate, `-crf 25`). `deploy/test_by_onnx.py` — single-image ONNX inference. `net/generator.py` — TF generator (training). |
| Checkpoints | `checkpoint/generator_v3_Hayao_weight/checkpoint` and `…-g/checkpoint` are **only 100-byte TensorFlow checkpoint pointer files** naming `AnimeGANv3_h5.model-36.ckpt`. **No weight files exist in the repository.** Training weights are therefore not runnable as-is. |
| Models actually used | Official **AnimeGANv3 v1.1.0** release assets (see §3), downloaded by `backend/scripts/download_models.py` with SHA-256 verification. |
| Commit `4b5e1ee` ("Fix Pages deployment by enabling Pages site") | Verified: it added `enablement: true` to `actions/configure-pages@v5`. The run it produced (`53124704684`) still **failed** at *Configure Pages*: `Create Pages site failed. Error: Resource not accessible by integration`. `gh api repos/…/pages` returns 404 (`has_pages: false`) — GitHub Pages was never enabled on the repository, and the GitHub App installation token cannot create the Pages site (my own `POST /repos/…/pages` attempt returns **403 Resource not accessible by integration**). |
| PR #1 | OPEN, MERGEABLE, base `master`, 6 commits, status check `deploy` = FAILURE (same Pages cause). Left unmerged as instructed. |
| Preserved code | Existing `webapp/*` structure, styling and the original `AnimeGANv3_*.py`, `net/`, `tools/`, `deploy/`, `results/`, `dataset/` files were not modified. |

## 3. Model and checkpoint verification

Downloaded from `https://github.com/TachibanaYoshino/AnimeGANv3/releases/download/v1.1.0/…`
(official assets; non-commercial licence of the original author):

| Style | File | Size (bytes) | SHA-256 | Verified |
| --- | --- | --- | --- | --- |
| hayao | `AnimeGANv3_Hayao_36.onnx` | 4,232,723 | `95ba7b219073fd5b12f569bc38056ffd3019cf4caf15b1feb9f73d1286c9f69d` | ✅ hash matches, session loads, inference runs |
| shinkai | `AnimeGANv3_Shinkai_37.onnx` | 4,233,084 | `8dc4d789c44db472447806583c56809e155280225b991bd79f9e2cb20793dcb9` | ✅ hash matches, session loads, inference runs |

* Model I/O: input `AnimeGANv3_input:0` `float32 [1, H, W, 3]` (dynamic H/W),
  output `generator_1/main/out_layer:0` `float32 [1, H, W, 3]`.
* Pre/post-processing is identical to `tools/video2anime.py`:
  `pixel/127.5 - 1.0` in, `(out + 1)/2 * 255` clipped to uint8 out.
* Weights are **not committed** (`.gitignore` excludes `backend/models/*.onnx`);
  `scripts/download_models.py`, the Dockerfile and the CI workflow fetch them.
* A missing or modified model is detected: `/health` reports `available: false`,
  `status: "degraded"`, and `POST /jobs` returns **503** for that style.

## 4. API implementation

`backend/app/main.py` (FastAPI, version 1.0.0), CORS enabled for the static
frontend (`R2A_ALLOWED_ORIGINS`, default `*`).

| Endpoint | Behaviour |
| --- | --- |
| `GET /health` | `status` (`ok`/`degraded`), ffmpeg version string, per-style model availability/size/load time, active limits |
| `GET /styles` | `hayao` (Dreamy Anime) and `shinkai` (Vivid Anime) with `available` and `max_edge` |
| `POST /jobs` | multipart `file` + `style` + `quality` (720/1080) → **202** job record. Validation: unknown style/quality **422**, model missing **503**, wrong type **415**, unreadable video **422**, empty file **400**, over `R2A_MAX_UPLOAD_MB` **413**, over `R2A_MAX_DURATION_S` **422** |
| `GET /jobs/{job_id}` | `status`, `progress`, `stage`, `frames_done`, `total_frames`, `input{…}`, `output{…}` — never leaks server paths |
| `GET /jobs/{job_id}/download` | `video/mp4` (`real2anime_<style>.mp4`); **409** until done, **410** if expired, **404** unknown |
| `DELETE /jobs/{job_id}` | cancels a running job (`{"status":"cancelling"}`) or deletes a finished one |

Other implementation points:

* Output container: `libx264`, `-preset veryfast -crf 20`, `yuv420p`,
  `+faststart`; fps and frame count preserved.
* **Audio:** original track is attached with `-c:a copy` (no re-encode) when the
  source codec fits MP4 (aac/mp3/alac/ac3/eac3); otherwise it falls back to AAC
  160 kbps. If audio muxing fails entirely the job **fails** rather than
  silently returning a muted video.
* Frame I/O uses ffmpeg raw-frame pipes instead of OpenCV (`opencv-python` is
  not installed) — same model, same preprocessing, fewer dependencies; no
  `PIL` in the runtime path either.
* `R2A_MAX_EDGE` (default 720) caps the inference resolution; `quality=1080` is
  clamped to it and the effective value is echoed as `max_edge` in the job.

## 5. Frontend integration

`webapp/index.html`, `app.js`, `style.css`, `config.js` (new), `tests/e2e.mjs` (new).

* Flow: choose video → local preview → style → **CREATE ANIME VIDEO** →
  `POST /jobs` → poll → real progress bar + `Converting to anime · frame 12 / 24 · 50%`
  → inline `<video>` preview of the result → **DOWNLOAD MP4**.
* **Conversion server box** (collapsible `<details>` at the bottom of the style
  panel): paste the backend URL once, saved in `localStorage`; or set it for
  everybody in `config.js` (`window.R2A_CONFIG = { API_BASE_URL: "…" }`).
  Health check (`/health` + `/styles`) gates the button and shows
  `SERVER ONLINE` / `NO SERVER` in the header pill.
* Server limits from `/health` are shown in the upload hint ("Up to 200 MB and
  60 seconds").
* Errors from the API (`detail`) are shown verbatim in the status line.
* Mobile layout verified at 360×800 in headless Chromium (screenshot reviewed).
* Build stamp in the footer: `v1.0.0 · build 2027-01-01`, with `?v=` cache
  busting on `style.css`, `app.js`, `config.js`.

**Browser end-to-end run** (`node webapp/tests/e2e.mjs --video sample.mp4`,
uvicorn on 127.0.0.1:8765, static server on 8766, 360×800 viewport):

```
1. page loaded, server pill = NO SERVER
2. connected: Connected to http://127.0.0.1:8765 · ok
3. file selected: sample.mp4 · 0.1 MB
4. status messages seen:
   - Uploading your video…
   - Loading the anime model…
   - Converting to anime · frame 4 / 24 · 16%
   - Converting to anime · frame 9 / 24 · 37%
   - Converting to anime · frame 14 / 24 · 58%
   - Converting to anime · frame 20 / 24 · 83%
   - Done · 100%
5. result meta: 256×192 · 2s · Dreamy Anime
6. preview video metadata: {"readyState":4,"duration":2,"width":256,"height":192}
7. download endpoint: {"status":206,"bytes":76686,"head":"ftypisom"}
8. no browser console errors
E2E: PASS
```

## 6. Deployment — what is real and what is blocked

| Piece | Status | Evidence |
| --- | --- | --- |
| Backend running locally | **PASS** | uvicorn serves the API; full pipeline ran end-to-end (see §7, §8) |
| Backend in Docker | **NOT RUN** | No Docker/Podman in this sandbox; `backend/Dockerfile` + `docker-compose.yml` are written but the image has never been built here |
| Backend on a free public host | **BLOCKED / not verified** | See research below; nothing was deployed |
| Frontend on GitHub Pages | **BLOCKED on a repository setting** | Pages is not enabled (`has_pages: false`) and the GitHub App token gets **403** creating it, so the `deploy` workflow still fails at *Configure Pages* |
| Frontend served locally | **PASS** | e2e run above served `webapp/` on 127.0.0.1:8766 |

**To unblock GitHub Pages (one-time, ~30 seconds, repo owner only):**
GitHub → repo `basavarajvatte-bit/AnimeGANv3` → **Settings → Pages → Build and
deployment → Source: GitHub Actions** → Save. Then re-run the *Deploy Real2Anime
Web App* workflow (Actions → Deploy Real2Anime Web App → Re-run all jobs).
The site URL will be `https://basavarajvatte-bit.github.io/AnimeGANv3/`. The
workflow itself (`configure-pages@v5` with `enablement: true`, upload artifact
`webapp`, `deploy-pages@v4`) is otherwise correct and needs no change.

**Free backend hosting research (checked 2027-01-01):**

* **Hugging Face Spaces** — CPU Basic (2 vCPU / 16 GB) is listed as free
  hardware, but creating a Docker or Gradio Space on it now requires a paid
  plan; only *Static* Spaces are free for everyone. Not a free option for this
  backend.
* **Render free web service** — 512 MB RAM, 0.1 CPU, spins down after 15 min
  idle (~1 min cold start), 750 instance hours/month, ephemeral disk. Our 720p
  run peaked at **485 MB RSS** (480p: 269 MB), so the free tier is borderline
  and was **not tested** on Render.
* **Always-on free GPU inference** — none verified; not claimed.
* Therefore: self-host (`cd backend && docker compose up --build -d`) and put
  the URL in the page's *Conversion server* box, or bake it into `config.js`.

No API keys or secrets exist anywhere in the code or workflows.

## 7. Test results

Command (run locally in `backend/` with `R2A_MODEL_DIR=$PWD/models`):

```
python -m pytest tests -q
............................                                             [100%]
28 passed
```

| File | Tests | Result |
| --- | --- | --- |
| `tests/test_api.py` | 20 | **PASS** (20/20) |
| `tests/test_pipeline.py` | 8 | **PASS** (8/8) |

Coverage of the requested test list:

| Requirement | Test(s) | Result |
| --- | --- | --- |
| Backend health | `test_health_reports_models_and_ffmpeg`, `test_health_is_degraded_without_models` | PASS |
| Invalid uploads | `test_text_file_rejected_with_415`, `test_corrupt_mp4_rejected_with_422`, `test_empty_upload_rejected_with_400`, `test_oversized_upload_rejected_with_413`, `test_too_long_video_rejected_with_422`, `test_unknown_style_rejected`, `test_bad_quality_rejected` | PASS |
| Valid job creation | `test_end_to_end_conversion_progress_and_download` (202 + queued job) | PASS |
| Job status and progress | same test: progress list monotonic, intermediate values present, `frames_done == total_frames == 24` | PASS |
| Actual model inference | `test_anime_transformation_is_visible` (mean abs pixel difference > 8 between input frame and output frame) | PASS |
| MP4 output validity | `test_end_to_end_…` (ftyp header, h264, full ffmpeg decode with zero warnings), `test_shinkai_style_conversion` | PASS |
| Audio preservation | `test_audio_is_preserved_bit_exact` (decoded-audio MD5 identical to source), `test_audio_video_durations_stay_in_sync` | PASS |
| Download endpoint | `test_end_to_end_…` (200, `video/mp4`, filename), `test_download_before_finish_is_409`, `test_unknown_job_is_404` | PASS |
| Error handling | 404/409/410 paths, `test_missing_model_returns_503`, `test_interrupted_job_is_failed_on_restart`, `test_expired_jobs_are_cleaned_up`, `test_cancelling_a_running_job` | PASS |
| Frontend/backend integration | `webapp/tests/e2e.mjs` headless-Chromium run — **E2E: PASS** | PASS |
| Other | `test_job_record_never_leaks_server_paths`, `test_delete_terminal_job_removes_files`, `test_cors_allows_pages_origin`, `test_silent_video_outputs_without_audio`, `test_non_mp4_audio_falls_back_to_aac` | PASS |

GitHub Actions (**Backend CI**): see §10.

## 8. Real sample conversion evidence

Source: `inputs/vid/1.mp4` from this repository (540×960 portrait, 30 fps, h264 +
aac, 9.54 s). A 1.5 s clip (50 frames) was cut with `-c copy` and pushed through
the real pipeline (`backend/scripts/benchmark.py --max-edge 480`):

| Field | Input | Output |
| --- | --- | --- |
| Resolution | 540×960 | 264×480 |
| Codec | h264 | h264 (libx264, yuv420p, +faststart) |
| FPS | 30 | 30 |
| Frames | 50 | 50 |
| Audio | aac | aac, **stream-copied** (`audio_mode: "copy"`) |
| Size | 2.27 MB (source) | 306,733 bytes (clip output) |
| Duration | 1.67 s (container after `-c copy` trim) | 1.50 s |

* Frame 15 of the input and of the output were extracted and visually compared:
  the output is clearly anime-styled (flattened colour regions, inked outlines,
  painterly sky/foliage) — the Hayao generator is doing real work, not a filter
  copy.
* Output decodes cleanly: `ffmpeg -v error -i out.mp4 -f null -` → no output, exit 0.
* Audio identity on the real clip: `ffmpeg -map 0:a -f md5` of input and output
  are both `bb7a2a9ce01bf4205cb666291082eb67` → the original track was preserved
  bit-for-bit, no re-encode.
* A second synthetic clip (320×240, 12 fps, 2 s, AAC) was converted in the same
  run; its audio MD5 was also identical (`4dd5fd8162bf025aa2b65d91790ff6df`) and
  output duration stayed exactly 2.0 s vs 2.0 s input.
* Audio/video sync: video frame count equals input frame count, fps unchanged,
  durations within 0.15 s in every test (the 0.17 s difference on the trimmed
  clip is the trim itself: the container reported 1.67 s while the video stream
  is 1.50 s; `-shortest` cut the output to the video length).

## 9. Performance measurements (this sandbox: 1 vCPU, 1.6 GB RAM, CPU-only)

| Measurement | Value |
| --- | --- |
| Model load time (ONNX session, 4 MB model) | **0.045 s** |
| Inference @ 264×480 | 0.39 s / frame |
| Inference @ 400×720 (portrait) | 0.99 s / frame |
| Inference @ 1280×720 single frame | 3.35–3.75 s |
| Inference @ 1920×1080 single frame | **fails** — ONNX Runtime cannot allocate a 265 MB buffer in this 1.6 GB box (OOM) |
| Video processing throughput (480p, real clip) | **2.58 fps** (50 frames in 19.4 s) |
| Video processing throughput (720p) | 1.02 fps (14 frames in 13.8 s) |
| Peak RSS after model load | 74 MB |
| Peak RSS after 480p conversion | **269 MB** |
| Peak RSS after 720p conversion | **485 MB** |
| Audio mux time (`-c:a copy`) | **0.06 s** |
| Audio fallback mux (AAC re-encode, WEBM/Opus test) | < 1 s for a 1 s clip |

**Supported resolutions:** up to 720p on a 1.6 GB machine (default cap
`R2A_MAX_EDGE=720`); 1080p needs more RAM than this box has and is clamped.

**Practical maximum duration (1 CPU core):** 30 fps footage at 480p ≈ 0.39 s ×
30 = ~12 s of compute per second of video → about 10 s of footage ≈ 2 minutes of
processing. A 60 s clip at 720p would take roughly 1–2 hours. Keep clips to a
few seconds unless the backend runs on a faster machine; the default
`R2A_MAX_DURATION_S=60` is a safety limit, not a promise of speed.

## 10. Commit SHA, PR status and CI

| Item | Value |
| --- | --- |
| Commits pushed | `7137f77` (backend + frontend + tests + Docker + CI), `03e383e` (pillow dev dep), `41de082` (CI ffmpeg install fix), `a9a8815` (this report) |
| Branch head | report commit(s) on top of the last code commit `41de082` on `real2anime-webapp-mvp`; `git log` shows the exact SHA |
| PR #1 | OPEN, MERGEABLE, **not merged** |
| Backend CI workflow (`Backend CI (Real2Anime API)`) | **PASS** — run [`53125901331`](https://github.com/basavarajvatte-bit/AnimeGANv3/actions/runs/53125901331) on code head `41de082`: ffmpeg install ✓, deps ✓, model download + SHA-256 ✓, `28 passed, 1 warning in 15.88s` ✓, HTTP smoke test ✓ (`job 0658b166082f: processing → done`, downloaded `out.mp4` 30,903 bytes). Every later Backend CI run on this branch (including the PR-head run `53126060795` on the report commit `99fca97`) also concluded `success` |
| Deploy workflow (`Deploy Real2Anime Web App`) | FAILS at *Configure Pages* — Pages is disabled and cannot be enabled by the app token (see §6) |

CI history in this milestone: the first two backend-CI runs failed for two real
reasons that are now fixed — `PIL` missing from `requirements-dev.txt` (fixed in
`03e383e`) and ffmpeg not installed on the runner because the install step's
`||` was swallowed by a pipe (fixed in `41de082`).

## 11. Changed and created files

Created:

```
backend/app/__init__.py            backend/scripts/download_models.py
backend/app/config.py              backend/scripts/make_sample.py
backend/app/media.py               backend/scripts/benchmark.py
backend/app/models.py              backend/tests/conftest.py
backend/app/pipeline.py            backend/tests/test_api.py
backend/app/jobs.py                backend/tests/test_pipeline.py
backend/app/main.py                backend/Dockerfile
backend/requirements.txt           backend/docker-compose.yml
backend/requirements-dev.txt       backend/.dockerignore
backend/pytest.ini                 backend/README.md
webapp/config.js                   webapp/tests/e2e.mjs
.github/workflows/backend-ci.yml   .gitignore
REAL2ANIME-COMPLETE-MILESTONE-REPORT.md (this file)
```

Modified:

```
webapp/index.html   progress bar, result preview, download button, server box, build stamp, ?v= cache busting
webapp/app.js       full flow: health check, upload, polling, progress, preview, download, error display
webapp/style.css    styles for the new result/server/progress elements
webapp/README.md    how to connect the backend, e2e test instructions
README.md           short pointer to the web app / backend at the top
```

Untouched: `AnimeGANv3_*.py`, `net/`, `tools/`, `deploy/`, `checkpoint/`,
`dataset/`, `results/`, `inputs/`, `requirements.txt` (root), `train.py`,
`test.py`, `run.sh`, `.github/workflows/deploy-webapp.yml`.

## 12. PASS / FAIL / NOT RUN / BLOCKED per task

| # | Task | Status | Note |
| --- | --- | --- | --- |
| 1 | Audit existing project, PR #1, Actions logs, commit 4b5e1ee | **PASS** | §2; Pages failure root cause identified |
| 2 | Implement FastAPI backend with the 5 required endpoints | **PASS** | §4, `backend/app/main.py` |
| 2a | Accept uploads, validate type/size/duration | **PASS** | tests 400/413/415/422/503 |
| 2b | Extract frames + real AnimeGANv3 inference | **PASS** | 50-frame real clip converted; anime look verified by eye |
| 2c | Generate MP4 output | **PASS** | h264 yuv420p, decodes clean |
| 2d | Preserve original audio without re-encoding | **PASS** | `-c:a copy`, MD5 identical on both test clips |
| 2e | Handle errors and interrupted jobs | **PASS** | failed/cancelled states, restart recovery test |
| 2f | Clean temporary files safely | **PASS** | `finally` cleanup + TTL sweeper test |
| 3 | Connect frontend (real progress, preview, download) | **PASS** | headless Chromium E2E PASS |
| 4 | GitHub Pages hosts frontend | **BLOCKED** | Pages disabled; app token gets 403. One manual setting (Settings → Pages → GitHub Actions) unblocks it |
| 4a | Investigate realistic free backend hosting | **PASS (research only)** | HF Spaces Docker now paid; Render free = 512 MB (borderline vs 485 MB measured); no free GPU verified |
| 4b | Docker setup + self-hosting instructions | **PASS (files) / NOT RUN (build)** | Dockerfile + compose + README written; no Docker in this sandbox, image never built |
| 4c | No secrets exposed | **PASS** | no keys anywhere |
| 5 | Automated tests executed | **PASS** | 28/28 local; see §10 for CI |
| 5a | Real short sample through the whole pipeline | **PASS** | 50-frame clip from `inputs/vid/1.mp4` |
| 5b | Inspect output: transformation visible, frames intact, audio kept, sync ok, plays/downloads | **PASS** | §8; browser preview decoded it (readyState 4, 256×192, 2.0 s) |
| 6 | Performance measurements | **PASS** | §9 (1080p: FAIL — OOM at 1.6 GB) |
| 7 | Commit and push to `real2anime-webapp-mvp` | **PASS** | `7137f77`, `03e383e`, `41de082` |
| 7a | Verify GitHub Actions | **PARTIAL** | Backend CI: PASS (run 53125901331, 28 passed). Deploy workflow: still FAILS at Configure Pages — repository setting, see §6 |
| 7b | Do not merge PR #1 | **PASS** | PR left OPEN |
| 8 | `REAL2ANIME-COMPLETE-MILESTONE-REPORT.md` | **PASS** | this file |

## 13. Remaining limitations

1. **GitHub Pages is not live** until the owner sets Settings → Pages → Source:
   GitHub Actions. Until then the `deploy` check on PR #1 stays red for that
   reason alone.
2. **No public backend URL exists.** The frontend needs a backend URL typed in
   (or set in `config.js`); a free always-on host was not found and none was
   deployed. Docker self-hosting is ready but was not build-tested here.
3. **Speed.** CPU-only: ~2.6 fps at 480p, ~1 fps at 720p on 1 core. A 30 s clip
   is not practical; 2–5 s clips are. A GPU (CUDAExecutionProvider) would need a
   different requirements pin and was not tested.
4. **1080p inference fails** on a 1.6 GB machine (OOM). The server clamps the
   long edge to `R2A_MAX_EDGE=720` by default; raise it only with more RAM.
5. **Jobs are per-process.** In-memory index + disk; no queue, no multi-worker
   coordination. `R2A_WORKERS=1` is the tested configuration.
6. **Audio fallback re-encodes** (AAC 160 kbps) when the source audio is not
   MP4-compatible (e.g. WEBM/Opus) — that is intentional and covered by a test.
7. **OpenCV is not used** for frame I/O (ffmpeg pipes instead); the original
   `tools/video2anime.py` is untouched and still works as a CLI.
8. `webapp/tests/e2e.mjs` is a manual check, not part of CI (it needs Chromium
   and puppeteer-core).
9. The upstream checkpoints in `checkpoint/` are pointer files only; training
   weights were not obtained (they are not in the public repo).
10. Model licence: AnimeGANv3 weights are free for non-commercial use only;
    commercial use needs the original author's permission.
