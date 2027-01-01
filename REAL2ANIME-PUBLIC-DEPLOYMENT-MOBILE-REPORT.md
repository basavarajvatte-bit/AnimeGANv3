# Real2Anime Studio — Public Deployment & Mobile End-to-End Milestone Report

- **Repository:** `basavarajvatte-bit/AnimeGANv3`
- **Branch:** `real2anime-webapp-mvp`
- **PR:** #1 — OPEN, not merged
- **Date:** 2027-01-01 (IST)
- **Code commit for this milestone:** `e68f1d9` (plus this report's commit on top)
- **Test machine:** Debian 12 sandbox, 1 vCPU, 1.6 GB RAM, no GPU, headless Chromium 158 (WebCodecs available on a secure localhost origin), Node 20, Python 3.12.

Short version: **a public backend could not be deployed** — no hosting account
or token for any free provider exists in this environment, and GitHub Pages is
still switched off at the repository level (one setting the owner has to tap).
So the app was made to **convert entirely on the phone, in the browser** — real
AnimeGANv3 inference, no server, no upload, no laptop — and that path is tested
end-to-end at a 360×800 phone viewport.

---

## 1. What was already working (verified, not redone)

| Item | State at start of this milestone |
| --- | --- |
| FastAPI backend + AnimeGANv3 ONNX pipeline (Hayao/Shinkai), ffmpeg audio `-c:a copy` | working, 28 tests passing |
| `webapp/` upload → style → progress → preview → download | working against a local backend |
| Backend CI (`Backend CI (Real2Anime API)`) | green on `846d8c8` (runs 53125901331, 53126060795, 53126206918) |
| PR #1 | OPEN, MERGEABLE |
| GitHub Pages | **not enabled** (`has_pages: false`) |
| Public frontend URL | none |
| Public backend URL | none (no `API_BASE_URL` anywhere) |

Re-verified this milestone: `gh api repos/…/pages` → 404; `POST /repos/…/pages`
with `{"build_type":"workflow"}` → **403 Resource not accessible by integration**
(retried once, same answer as last milestone — not retried again). The `deploy`
workflow therefore still fails at *Configure Pages*; the workflow file itself is
correct.

## 2. What was completed in this milestone

### 2.1 On-device conversion (the practical way to run it on a phone with no server)

New `webapp/ondevice.js` (~400 lines) runs the **same official AnimeGANv3 ONNX
model** inside the browser:

```
<video> seek → canvas → ONNX Runtime Web (WASM, 1 thread) → per-frame anime
→ WebCodecs VideoEncoder (H.264/avc1) → mp4-muxer → MP4 Blob
→ original audio decoded with AudioContext, re-encoded (AAC if the browser can, else Opus) and muxed
```

* Models are served from the site itself: `webapp/models/AnimeGANv3_Hayao_36.onnx`
  and `…_Shinkai_37.onnx` (4.2 MB each, official v1.1.0 assets, SHA-256 verified
  by the backend downloader; committed here so the static site is self-contained).
* onnxruntime-web 1.31.1 (`ort.min.js` + 14.8 MB wasm) and mp4-muxer 5.2.2 come
  from jsDelivr on first use (browser cache after that).
* Progress is `frames_done / total_frames` from the real loop, plus measured
  `s/frame`.
* Hard cap: **120 frames** per clip (≈4 s at 30 fps) — a phone CPU is slow, and
  the page says so instead of hanging.
* Browsers without WebCodecs get an explicit `NOT SUPPORTED` state.
* Audio: `AudioEncoder` AAC (`mp4a.40.2`) when supported (Android Chrome), else
  Opus in MP4, else a clearly-labelled video-only file.

### 2.2 Automatic mode selection (no settings box for normal users)

* `config.js` has `API_BASE_URL: ""` → page uses **on-device** mode and shows
  `ON-DEVICE` in the header pill. No URL to type, nothing to configure.
* If a backend URL is ever set in `config.js`, the page uses **server** mode
  automatically: pill `CONNECTING` → `SERVER ONLINE` (only after a real
  `/health` + `/styles` check succeeds) or `SERVER OFFLINE` with a plain message.
* The manual "Conversion server" box is gone from the normal UI; it appears only
  with `?dev=1` (developer fallback).
* Verified states: `ON-DEVICE`, `CONNECTING`, `SERVER ONLINE`, `SERVER OFFLINE`
  (dead port 9 → "The conversion server is offline or unreachable", button
  disabled), `NOT SUPPORTED` (no WebCodecs — code path, not exercised in a real
  old browser).
* Quality selector: 480p / 720p / 1080p, where 1080p is hidden unless the server
  reports `max_edge ≥ 1080`; on-device defaults to 480p.
* While converting, the main button becomes **CANCEL** (server: `DELETE /jobs/{id}`;
  on-device: stops the frame loop).

### 2.3 Backend hardening (Phase 6)

| Requirement | What was done | Test |
| --- | --- | --- |
| One user cannot reach another's job | job ids are now **128-bit** random hex and act as the capability token; malformed ids rejected before any lookup | `test_malformed_job_id_is_rejected`, `test_well_formed_but_unknown_job_is_404` |
| Restrict CORS | default allow-list = GitHub Pages origin + localhost dev origins (was `*`) | `test_cors_allows_pages_origin`, `test_cors_blocks_other_origins` |
| Job limits | queue cap `R2A_MAX_QUEUE=10` → 429; per-IP hourly limit `R2A_MAX_JOBS_PER_HOUR=20` → 429 | `test_queue_full_returns_429`, `test_rate_limit_returns_429` |
| Interrupted uploads | any exception while receiving the body deletes the job folder and returns 400 | code path in `create_job` |
| No path traversal / no internal paths | id regex + response stripping (already) | `test_job_record_never_leaks_server_paths` |
| Upload type/size/duration | unchanged (415/413/422) | existing tests |
| Temp cleanup | unchanged (finally + TTL sweeper) | existing tests |
| No secrets in frontend | none; `config.js` holds only an optional public URL | — |

`/health` now also reports `queue: {active, max}` and the two new limits.

### 2.4 Other

* Backend accepts `quality=480` as well (used by on-device defaults and the
  server's own 480p path); 999 is still rejected.
* READMEs updated: `webapp/README.md` (two modes, limits, licence, how to run the
  e2e scripts), `backend/README.md` (new limits, security section, honest
  hosting notes), build stamp `v1.1.0 · build 2027-01-01`.

## 3. Public frontend URL and verified status

**NOT DEPLOYED — BLOCKED.** `https://basavarajvatte-bit.github.io/AnimeGANv3/`
is not live; it has never been fetched successfully (the sandbox cannot even
reach `*.github.io` — not allow-listed — so verification would have needed the
workflow to succeed first).

* **Exact blocker:** GitHub Pages is not enabled on the repository and the
  GitHub App installation token cannot enable it.
* **Why:** `POST /repos/basavarajvatte-bit/AnimeGANv3/pages` →
  `403 Resource not accessible by integration`; the workflow's own token fails
  the same way (`Create Pages site failed. Error: Resource not accessible by
  integration`).
* **Attempted:** API call twice across two milestones (same 403), workflow
  re-runs, `configure-pages@v5` with `enablement: true`.
* **What remains:** one manual setting — GitHub → repo → **Settings → Pages →
  Build and deployment → Source: GitHub Actions → Save**; then Actions →
  *Deploy Real2Anime Web App* → *Re-run all jobs*. No code change needed.

## 4. Public backend URL and verified status

**NOT DEPLOYED — BLOCKED (no credentials).** No Render / Railway / Fly.io /
Koyeb / Hugging Face / Google Cloud account or token exists in this
environment (`env` has only the GitHub token; the Cloudflare integration is not
authorised and Cloudflare Workers could not run ONNX Runtime anyway). Deploying
to any of them requires the owner to sign in and add payment details for most,
which this milestone forbids me from assuming.

## 5. Hosting providers — actual free-plan facts (checked 2027-01-01)

| Provider | RAM / CPU | Sleep | Persistent disk | Docker | Usable without payment details | Verdict for this backend |
| --- | --- | --- | --- | --- | --- | --- |
| **Render** free web service | 512 MB, 0.1 CPU | spins down after 15 min idle, ~1 min cold start; 750 instance-hours/month | no (ephemeral) | yes | yes (no card for free plan) | Borderline: our 720p run peaked at 485 MB RSS, 480p at 269 MB. 480p would likely fit, 720p would OOM. **Not tested on Render.** |
| **Hugging Face Spaces** | CPU Basic 2 vCPU / 16 GB listed as free hardware | sleeps after inactivity | ephemeral | yes | **no** — creating a Docker or Gradio Space on CPU Basic now requires a paid plan (PRO); only Static Spaces are free for everyone | Not free for this workload |
| **Railway / Fly.io / Koyeb** | small free allowances, card often required | varies | paid | yes | no / card required | Not attempted |
| **Google Cloud Run** free tier | 1 vCPU, 512 MB–1 GB per request | scale to zero | no | yes | needs a billing account | Not attempted |
| **GitHub Pages** | static only | — | — | — | yes | Frontend only; currently blocked (see §3) |
| **Always-on free GPU** | — | — | — | — | — | **None found; not claimed.** |

Sources for the two checked numbers: Hugging Face Spaces docs (Docker/Gradio
Spaces need a paid plan; CPU Basic is free hardware) and Render's docs/pricing
(free web service 512 MB RAM, 0.1 CPU, 15-minute idle spin-down, 750 instance
hours/month, ephemeral filesystem).

## 6. Does automatic backend connection work?

Yes, the mechanism is tested — **but there is no deployed backend to point it
at**, so the app currently runs in on-device mode.

* Set `window.R2A_CONFIG.API_BASE_URL` in `config.js` → page auto-connects:
  pill `CONNECTING` → `SERVER ONLINE` after `/health` + `/styles` succeed, else
  `SERVER OFFLINE`. Verified in the server-mode browser run (§7.1).
* Empty → `ON-DEVICE`, no user input at all. Verified (§7.2).

## 7. Real conversion tests

### 7.1 Server mode (local backend, headless Chromium 360×800, `?dev=1`)

```
2. connected: Connected to http://127.0.0.1:8765 · ok
4. Uploading your video… → Loading the anime model… → Converting to anime · frame 4 / 24 · 16% … → Done · 100%
5. result meta: 256×192 · 2s · Dreamy Anime · server
6. preview video metadata: {"readyState":4,"duration":2,"width":256,"height":192}
7. download endpoint: {"status":206,"bytes":76686,"head":"ftypisom"}
   no browser console errors
E2E: PASS
```

### 7.2 On-device mode (no server, headless Chromium 360×800)

```
1. mode pill = ON-DEVICE
2. invalid file → Please choose a video file (MP4, MOV or WEBM).   (button stays disabled)
3. file selected: sample.mp4 · 0.1 MB
4. Loading the anime model on this phone… → Preparing the original audio… →
   Converting on this phone · frame 1 / 48 · 2% · 2.2 s/frame … frame 10 / 48 · 21% · 1.1 s/frame
5. result meta: 320×240 · 2.0s · 48 frames · on this phone · audio kept (opus)
6. preview video metadata: {"readyState":4,"duration":2,"width":320,"height":240}
7. saved ondevice-out.mp4 96655 bytes
   no console errors
E2E-ONDEVICE: PASS
```

Output file checked with ffmpeg: `h264 (Constrained Baseline) 320x240 24 fps`,
`opus 48000 Hz mono`, duration 2.00 s, decodes clean, and frame 20 differs from
the source frame by **mean abs difference 27.85** (real anime transformation,
not a copy). Server-mode output (earlier milestone, same code path): `h264
yuv420p`, AAC stream-copied, audio MD5 identical to the input.

### 7.3 Failure handling checked

* text file chosen → refused with a message, button stays disabled (on-device).
* backend unreachable (port 9) → pill `SERVER OFFLINE`, status "The conversion
  server is offline or unreachable. Try again in a minute.", button disabled.
* server 415/413/422/503, cancelled jobs, expired jobs, restart recovery — the
  34-test pytest suite (§11).

## 8. Audio preservation

| Mode | Result |
| --- | --- |
| Server | Original track **stream-copied** (`-c:a copy`); decoded-audio MD5 identical to the source on both test clips (verified in the previous milestone, tests still green). |
| On-device | Audio is decoded with `AudioContext` and **re-encoded** by WebCodecs: AAC (`mp4a.40.2`) where the browser supports encoding it (Android Chrome), otherwise **Opus in MP4**. The test Chromium has no AAC encoder, so the run produced Opus — the file plays in Chrome/Android and decodes cleanly in ffmpeg. This is not bit-identical, and the UI says which codec was used. |
| Not checked | AAC encoding path on a real Android phone (no device here). |

## 9. Conversion speed and performance (measured here)

| Measurement | Server (1 vCPU) | On-device (headless Chromium, 1 vCPU) |
| --- | --- | --- |
| Per frame | 0.39 s @ 264×480; 0.99 s @ 400×720; 3.4 s @ 1280×720 | ~1.1 s/frame @ 320×240 (≈1.8 fps) after warm-up (2.2 s on the first frame) |
| Model load | 0.045 s (4 MB ONNX) | one-time download: 4.2 MB model + 14.8 MB wasm from CDN; session creation a few seconds |
| Peak RSS | 269 MB @ 480p; 485 MB @ 720p; 1080p OOM in 1.6 GB | not measured separately (browser process) |
| Audio | mux 0.06 s (copy) | re-encode ~1 s for a 2 s clip |
| 2 s / 12 fps clip (24 frames) | ~10 s end-to-end | 48 frames (24 fps estimate) in 44 s |

Expected on a real Android phone: on-device will be slower than this sandbox
(roughly 2–5× per frame is a reasonable guess, not a measurement). A 2–3 s clip
should still finish in a couple of minutes. **No measurement on a real phone was
possible here.**

## 10. Mobile E2E result

| Check | Result |
| --- | --- |
| Open the page at 360×800 (headless Chromium, mobile viewport, DPR 2) | PASS — layout reviewed in screenshots |
| Mode detected automatically (`ON-DEVICE`) | PASS |
| Invalid file refused | PASS |
| Upload real video, Hayao style | PASS |
| Real progress percentage changes | PASS (frame 1 → 48) |
| Job completes | PASS |
| Preview MP4 inline | PASS (`readyState 4`, 320×240, 2.0 s) |
| Download MP4 | PASS (blob → 96,655 bytes, decodes in ffmpeg) |
| Anime transformation present | PASS (mean abs diff 27.85) |
| Original audio present | PASS in the sense "audio track exists" — re-encoded to Opus here (AAC on Android Chrome) |
| Backend offline handling | PASS (`SERVER OFFLINE`) |
| Browser console errors | none in either run |
| Real Android phone | **NOT RUN** — no device; emulation only, as the brief allows |

Screenshots actually inspected this milestone: the on-device full-page capture
at 360×800 (header pill `ON-DEVICE`, upload panel, style cards, 480p selector,
`CREATE ANIME VIDEO`, progress bar at 100%, result panel "320×240 · 2.0s · 48
frames · on this phone · audio kept (opus)", DOWNLOAD MP4 button, footer
`v1.1.0 · build 2027-01-01`). The server-mode screenshot from the previous
milestone was also reviewed.

## 11. Test totals

```
cd backend && R2A_MODEL_DIR=$PWD/models python -m pytest tests
34 passed, 1 warning in 18.03s
```

| Suite | Tests | Passed | Failed | Skipped |
| --- | --- | --- | --- | --- |
| `tests/test_api.py` | 26 | 26 | 0 | 0 |
| `tests/test_pipeline.py` | 8 | 8 | 0 | 0 |
| **pytest total** | **34** | **34** | **0** | **0** |
| `webapp/tests/e2e-ondevice.mjs` | 1 browser run | PASS | 0 | — |
| `webapp/tests/e2e.mjs` (server) | 1 browser run | PASS | 0 | — |
| offline/error UI check | 1 run | PASS | 0 | — |

New tests this milestone: `test_well_formed_but_unknown_job_is_404`,
`test_malformed_job_id_is_rejected`, `test_health_reports_queue_and_limits`,
`test_queue_full_returns_429`, `test_rate_limit_returns_429`,
`test_cors_blocks_other_origins`.

GitHub Actions: `Backend CI (Real2Anime API)` runs the same 34 tests plus the
HTTP smoke test on every push; the on-device browser test is not in CI (it needs
Chromium and the jsDelivr CDN). Run `53134145604` on this milestone's commits:
**34 passed in 13.98 s**, smoke test `job 2805ebeecd0547c691f90f0a9f24d983:
processing → done` (128-bit job id). The `Deploy Real2Anime Web App` workflow
still fails at *Configure Pages* with the same 403 (see §3).

## 12. Git

| Item | Value |
| --- | --- |
| Milestone code commit | `e68f1d9` — "Convert on-device in the browser (onnxruntime-web + WebCodecs), auto mode, backend hardening" |
| Report commit | this file, on top of `e68f1d9` |
| Branch | `real2anime-webapp-mvp`, pushed to origin |
| Working tree | clean after the push |
| PR #1 | OPEN, not merged (as instructed) |

## 13. Remaining blockers

| Blocker | Why | What is needed |
| --- | --- | --- |
| GitHub Pages not live | Pages disabled at repo level; app token gets 403 | Owner taps Settings → Pages → Source: GitHub Actions |
| No public backend URL | No hosting credentials; no genuinely free always-on CPU host fits (HF Spaces Docker is now paid; Render free = 512 MB and would OOM at 720p) | Owner creates a Render/Railway/VPS service (card may be needed) and sets `API_BASE_URL` in `config.js` |
| On-device not tested on a real phone | No Android device in this environment | Open the page in Chrome on the phone once Pages is on |
| AAC on-device path untested | Test Chromium has no AAC encoder | Phone test will show `audio kept (aac)` or `(opus)` in the result line |
| 1080p | OOM at 1.6 GB (server) / not offered on-device | More RAM or a GPU |
| Speed | CPU-only | Shorter clips, or a GPU backend |

## 14. Exact action required from the user

1. On the phone: open GitHub → repo `basavarajvatte-bit/AnimeGANv3` →
   **Settings → Pages → Build and deployment → Source: GitHub Actions → Save**.
2. Then open the **Actions** tab → *Deploy Real2Anime Web App* → **Re-run all
   jobs** (or just wait — the next push to `webapp/` deploys by itself).
3. Open `https://basavarajvatte-bit.github.io/AnimeGANv3/` in Chrome on the
   phone. Nothing else to set up: the page will show `ON-DEVICE`, and
   `CHOOSE VIDEO → CREATE ANIME VIDEO → DOWNLOAD MP4` works with no server.

Optional, later: if you want faster conversion and longer clips, create a free
Render web service from `backend/Dockerfile` (or run it on any PC) and put its
URL into `webapp/config.js` → the page switches to server mode automatically.

## 15. Licence

The AnimeGANv3 ONNX models are the official v1.1.0 assets of
`TachibanaYoshino/AnimeGANv3` and are **free for non-commercial use only**;
commercial use needs the original author's permission. The model was not
replaced or altered. No paid API is used anywhere. No secrets are in the
frontend or in git.
