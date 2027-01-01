#!/usr/bin/env python3
"""Measure real pipeline performance (model load, fps, RAM, audio mux time).

Usage:
    python scripts/benchmark.py --input clip.mp4 --style hayao --max-edge 480 [--out bench.json]

The input must already exist (see scripts/make_sample.py for a synthetic one,
or trim any clip with: ffmpeg -i big.mp4 -t 2 -c copy clip.mp4).
"""
from __future__ import annotations

import argparse
import json
import resource
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import Settings  # noqa: E402
from app.models import ModelManager  # noqa: E402
from app.pipeline import convert_video  # noqa: E402


def peak_rss_mb() -> float:
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True)
    parser.add_argument("--style", default="hayao")
    parser.add_argument("--max-edge", type=int, default=480)
    parser.add_argument("--out", default=None)
    args = parser.parse_args()

    settings = Settings.from_env()
    manager = ModelManager(settings.model_dir)

    rss_before = peak_rss_mb()
    t0 = time.perf_counter()
    session = manager.get(args.style)
    load_seconds = round(time.perf_counter() - t0, 3)
    rss_after_load = peak_rss_mb()

    output = Path(args.out or "benchmark_out.mp4").with_suffix(".mp4")
    started = time.perf_counter()
    stats = convert_video(
        Path(args.input),
        output,
        session,
        session.get_inputs()[0].name,
        max_edge=args.max_edge,
    )
    wall = round(time.perf_counter() - started, 2)

    result = {
        "style": args.style,
        "max_edge": args.max_edge,
        "input": str(args.input),
        "output": str(output),
        "model_load_seconds": load_seconds,
        "wall_seconds": wall,
        "processing_fps": stats["processing_fps"],
        "seconds_per_frame": round(wall / stats["frames"], 3),
        "audio_mux_seconds": stats["timings_s"]["audio_mux"],
        "frames": stats["frames"],
        "peak_rss_mb": {"before": rss_before, "after_model_load": rss_after_load,
                        "after_conversion": peak_rss_mb()},
        "stats": stats,
    }
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
