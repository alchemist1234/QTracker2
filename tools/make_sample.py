"""Generate the bundled sample video (640x360, ~3 s, H.264 MP4, <=1 MB)."""

from __future__ import annotations

import argparse
import contextlib
import math
import os
from fractions import Fraction
from pathlib import Path

import av
import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "qtracker" / "resources" / "samples" / "sample.mp4"


def make_sample(
    out_path: str | Path = DEFAULT_OUT, *, width: int = 640, height: int = 360, frames: int = 90, fps: int = 30
) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(f".{out_path.name}.part")
    tmp_path.unlink(missing_ok=True)
    output = av.open(str(tmp_path), "w", format="mp4")
    closed = False
    completed = False
    try:
        stream = output.add_stream("libx264", rate=Fraction(fps, 1))
        stream.width = width
        stream.height = height
        stream.pix_fmt = "yuv420p"
        try:
            stream.options["preset"] = "medium"
            stream.options["crf"] = "24"
            stream.codec_context.gop_size = 30
        except Exception:
            pass
        particles = [
            (120.0, 110.0, 1.4, 0.4, 0.2),
            (260.0, 240.0, -0.9, 0.7, 1.3),
            (400.0, 140.0, 1.1, -0.6, 2.1),
            (500.0, 260.0, -0.7, -0.8, 0.9),
            (200.0, 70.0, 0.8, 1.0, 2.8),
            (330.0, 310.0, 1.2, -0.3, 4.0),
            (560.0, 90.0, -1.0, 0.5, 5.1),
        ]
        for index in range(frames):
            frame = np.full((height, width, 3), 18, dtype=np.uint8)
            # subtle illumination gradient
            grad = np.linspace(0, 18, width, dtype=np.float32)[None, :, None]
            frame = np.clip(frame.astype(np.float32) + grad, 0, 255).astype(np.uint8)
            for px, py, vx, vy, phase in particles:
                x = int(round(px + vx * index + 8 * math.sin(index / 15.0 + phase)))
                y = int(round(py + vy * index + 6 * math.cos(index / 18.0 + phase)))
                x = max(8, min(width - 9, x))
                y = max(8, min(height - 9, y))
                cv2.circle(frame, (x, y), 5, (238, 238, 238), -1)
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            vf = av.VideoFrame.from_ndarray(rgb, format="rgb24")
            for packet in stream.encode(vf):
                output.mux(packet)
        for packet in stream.encode():
            output.mux(packet)
        output.close()
        closed = True
        os.replace(tmp_path, out_path)
        completed = True
    finally:
        if not closed:
            with contextlib.suppress(Exception):
                output.close()
        if not completed:
            tmp_path.unlink(missing_ok=True)
    return out_path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Generate QTracker sample video")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    path = make_sample(args.out)
    print(f"Sample written: {path} ({path.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
