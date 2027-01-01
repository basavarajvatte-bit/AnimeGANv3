#!/usr/bin/env python3
"""Create small synthetic test videos with ffmpeg (no external assets needed).

Usage:
    python scripts/make_sample.py out.mp4 [--width 320] [--height 240] [--seconds 2] [--fps 12] [--no-audio]
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


def make_sample(
    path: Path,
    *,
    width: int = 320,
    height: int = 240,
    seconds: float = 2.0,
    fps: int = 12,
    audio: bool = True,
) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", f"testsrc2=size={width}x{height}:rate={fps}:duration={seconds}",
    ]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=44100:duration={seconds}"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", "-crf", "20"]
    if audio:
        cmd += ["-c:a", "aac", "-b:a", "96k", "-shortest"]
    cmd += [str(path)]
    subprocess.run(cmd, check=True, timeout=120)
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output")
    parser.add_argument("--width", type=int, default=320)
    parser.add_argument("--height", type=int, default=240)
    parser.add_argument("--seconds", type=float, default=2.0)
    parser.add_argument("--fps", type=int, default=12)
    parser.add_argument("--no-audio", action="store_true")
    args = parser.parse_args()
    out = make_sample(
        Path(args.output),
        width=args.width,
        height=args.height,
        seconds=args.seconds,
        fps=args.fps,
        audio=not args.no_audio,
    )
    print(f"wrote {out} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
