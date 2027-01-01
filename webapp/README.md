# Real2Anime Studio — Web App MVP

This folder contains the first mobile-friendly frontend milestone for the AnimeGANv3 fork.

## Included
- Responsive mobile-first upload interface
- Local video preview (the selected file stays in the browser)
- Hayao-inspired and Shinkai-inspired style selection UI
- Output quality selector and original-audio preference display
- Honest backend-not-connected state; no fake conversion or upload claim

## Current limitation
This is a frontend MVP only. The original repository's `tools/video2anime.py` is a command-line Python/ONNX pipeline, not an HTTP service. A separate GPU/CPU-capable backend must be deployed and integrated before the Create Anime action can submit jobs, report real progress, preserve audio, and return an MP4. Do not enable the button as a successful conversion until that backend is tested.

## Local preview
Open `index.html` in a browser or serve this folder with any static web server.

## Next milestone
Implement a secure job API and worker around the existing AnimeGANv3 inference code, validate model availability and runtime compatibility, use FFmpeg to mux original audio without unintended re-encoding, and add real job progress plus downloadable output. Keep upload size/duration limits configurable and never expose server filesystem paths or secrets.