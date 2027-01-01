#!/usr/bin/env python3
"""Download the official AnimeGANv3 ONNX models used by the backend.

Usage:
    python scripts/download_models.py [--model-dir DIR] [--style hayao|shinkai|all]

The weights are the official v1.1.0 release assets from
https://github.com/TachibanaYoshino/AnimeGANv3 (non-commercial use under the
author's licence). They are not committed to this repository.
"""
from __future__ import annotations

import argparse
import hashlib
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import Settings  # noqa: E402
from app.models import STYLES, sha256_of  # noqa: E402


def download(url: str, destination: Path, expected_sha: str) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp = destination.with_suffix(destination.suffix + ".part")
    print(f"-> {url}")
    with urllib.request.urlopen(url, timeout=120) as response, open(tmp, "wb") as out:
        total = int(response.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = response.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)
            done += len(chunk)
            if total:
                print(f"\r   {done * 100 // total}%", end="", flush=True)
    print()
    digest = sha256_of(tmp)
    if expected_sha and digest != expected_sha:
        tmp.unlink(missing_ok=True)
        raise SystemExit(f"sha256 mismatch for {destination.name}: got {digest}")
    tmp.replace(destination)
    print(f"   saved {destination} ({destination.stat().st_size} bytes, sha256 ok)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", default=None, help="default: $R2A_MODEL_DIR or backend/models")
    parser.add_argument("--style", default="all", choices=["all", *STYLES.keys()])
    parser.add_argument("--force", action="store_true", help="re-download even if a valid file exists")
    args = parser.parse_args()

    model_dir = Path(args.model_dir) if args.model_dir else Settings.from_env().model_dir
    targets = list(STYLES) if args.style == "all" else [args.style]
    for style in targets:
        meta = STYLES[style]
        dest = model_dir / meta["model_file"]
        if dest.is_file() and not args.force and sha256_of(dest) == meta["sha256"]:
            print(f"= {dest.name} already present and valid")
            continue
        download(meta["download_url"], dest, meta["sha256"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
