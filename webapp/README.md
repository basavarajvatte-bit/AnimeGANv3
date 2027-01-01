# Real2Anime Studio — Web App

Mobile-first frontend for turning a real video into an anime video with
AnimeGANv3. It is a static site: it can be hosted on GitHub Pages, and it talks
to the Python conversion backend in [`../backend`](../backend/README.md).

## What it does

1. Pick a video (MP4 / MOV / WEBM) — previewed locally before uploading.
2. Pick a style (Dreamy Anime = Hayao model, Vivid Anime = Shinkai model).
3. Tap **CREATE ANIME VIDEO** → the clip is uploaded to the backend.
4. The progress bar and the `frame 12 / 24 · 50%` line come from the backend
   job status (`GET /jobs/{id}`); nothing is faked or timed.
5. When the job finishes the converted MP4 plays inline and
   **DOWNLOAD MP4** saves it. Original audio is copied, not re-encoded.

## Connect the backend

The conversion server is a separate service (no always-on free GPU/CPU host was
available for it). Point the page at it once:

* Paste the backend URL (for example `http://192.168.1.20:8000` on your own
  network, or your deployed HTTPS URL) into the **Conversion server** box on
  the page and tap **Connect**. It is remembered in `localStorage`.
* To ship the URL with the site, set it in [`config.js`](./config.js):
  ```js
  window.R2A_CONFIG = { API_BASE_URL: "https://your-backend.example.com" };
  ```
  That is the one file to edit for a GitHub Pages deployment.

The backend allows cross-origin calls (`R2A_ALLOWED_ORIGINS=*` by default). If
the page is served over HTTPS, the backend must be HTTPS too — browsers block
mixed content.

## Files

| File | Purpose |
| --- | --- |
| `index.html` | Page structure (upload, style, quality, progress, result, server box) |
| `app.js` | Upload, job polling, progress, result preview and download |
| `style.css` | Mobile-first dark theme (360 px wide layout tested) |
| `config.js` | `API_BASE_URL` for the deployed backend |
| `tests/e2e.mjs` | Headless-Chromium end-to-end check against a real backend |

## Local preview

```bash
# terminal 1 — backend
cd ../backend && uvicorn app.main:app --port 8000
# terminal 2 — frontend
python3 -m http.server 8080
# open http://localhost:8080 and connect to http://localhost:8000
```

## End-to-end browser check

```bash
cd webapp
R2A_MODEL_DIR=../backend/models node tests/e2e.mjs --video /path/to/short-clip.mp4
```

It starts uvicorn and a static server, drives the page in headless Chromium at a
360×800 phone viewport (type the server URL, upload, convert, preview, download)
and prints `E2E: PASS` or the failing step. Needs `puppeteer-core` and Chromium.

## Build stamp

The footer shows `v1.0.0 · build 2027-01-01`. Bump it when the page changes, and
bump the `?v=` query on `style.css`, `app.js` and `config.js` in `index.html` so
phones do not keep an old cached copy.
