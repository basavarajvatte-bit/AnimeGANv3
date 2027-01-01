# Real2Anime Studio — Web App

Mobile-first frontend for turning a real video into an anime video with
AnimeGANv3. It is a **static site** (GitHub Pages) and it works with **no
server at all**: the AnimeGANv3 model runs inside the phone's browser.

## Two conversion modes (chosen automatically)

| Mode | When | How it works |
| --- | --- | --- |
| **On-device** (default) | `config.js` has no `API_BASE_URL` | onnxruntime-web (WebAssembly) runs `models/AnimeGANv3_*.onnx` in the browser, frame by frame; WebCodecs encodes H.264; mp4-muxer writes the MP4; the original audio is re-encoded to AAC/Opus when the browser can. Nothing is uploaded. |
| **Server** | `config.js` sets `API_BASE_URL`, or a developer opens the page with `?dev=1` and pastes a server URL | Uploads to the FastAPI backend in [`../backend`](../backend/README.md), polls `GET /jobs/{id}`, downloads the MP4. Faster, longer clips, audio stream-copied. |

The pill in the header shows the real state: `ON-DEVICE`, `CONNECTING`,
`SERVER ONLINE`, `SERVER OFFLINE`, or `NOT SUPPORTED` (browser has no WebCodecs).

Normal users never type a server URL. There is no settings box in the UI; the
`?dev=1` box is for development only.

## Workflow (phone, 360 px wide)

`CHOOSE VIDEO → SELECT ANIME STYLE → CREATE ANIME VIDEO → real progress % →
PREVIEW → DOWNLOAD MP4`

* Progress is the number of frames actually converted (on-device:
  `frame 12 / 48 · 25% · 1.1 s/frame`; server: `frame 12 / 24 · 50%`). No timer,
  no fake animation.
* The button turns into **CANCEL** while a conversion is running.
* Errors are shown in the status line (wrong file type, clip too long for
  on-device mode, model download failed, server offline, browser cannot encode…).

## Files

| File | Purpose |
| --- | --- |
| `index.html` | Page structure (upload, style, quality, progress, result) |
| `app.js` | Mode selection, upload/poll (server) or on-device conversion, result preview, download |
| `ondevice.js` | On-device pipeline: model download, frame extraction, ONNX inference, WebCodecs encode, MP4 mux, audio |
| `config.js` | `API_BASE_URL` — leave empty for on-device mode |
| `style.css` | Mobile-first dark theme (360×800 tested) |
| `models/` | Official AnimeGANv3 ONNX models (Hayao, Shinkai), 4.2 MB each |
| `tests/e2e-ondevice.mjs` | Headless-Chromium end-to-end check of on-device mode |
| `tests/e2e.mjs` | Headless-Chromium end-to-end check of server mode |
| `tests/ondevice-harness.html` | Minimal page used by the on-device prototype |

## Limits you should know

| | On-device | Server (defaults) |
| --- | --- | --- |
| Max clip | 120 frames (≈4 s at 30 fps, ≈10 s at 12 fps) | 60 s, 200 MB |
| Resolution | 480p default, 720p optional | 720p (`R2A_MAX_EDGE`), 1080p clamped |
| Speed | ~1.1 s/frame at 320×240 on the test machine (a phone is slower) | ~0.4 s/frame at 480p per CPU core |
| Audio | re-encoded to AAC (Android Chrome) or Opus (test Chromium) | stream-copied, bit-identical |
| Needs | internet on first use (jsDelivr CDN for onnxruntime-web + mp4-muxer; models come from this site) | the backend running |
| Upload | nothing leaves the phone | the clip is uploaded |

On-device mode needs **Chrome / Android Chrome 94+** (WebCodecs). It does not
work in older browsers — the page says so instead of failing silently.

## Model licence

The AnimeGANv3 ONNX models are the official v1.1.0 release assets of
`TachibanaYoshino/AnimeGANv3`, **free for non-commercial use only**. This app is
not cleared for commercial use. See `../backend/README.md`.

## Local preview

```bash
python3 -m http.server 8080        # from webapp/
# open http://localhost:8080        → on-device mode
# open http://localhost:8080/?dev=1 → also shows the developer server box
```

## End-to-end browser checks

```bash
# on-device mode (needs network for the CDN, plus Chromium + puppeteer-core)
node tests/e2e-ondevice.mjs --video /path/to/short-clip.mp4 --out /tmp/out.mp4

# server mode (starts uvicorn itself; needs backend/models/*.onnx)
R2A_MODEL_DIR=../backend/models node tests/e2e.mjs --video /path/to/short-clip.mp4
```

Both drive the real page at a 360×800 phone viewport and print `PASS` or the
failing step.

## Build stamp

Footer: `v1.1.0 · build 2027-01-01`. Bump it and the `?v=` query strings in
`index.html` when the page changes, so phones do not keep a cached copy.
