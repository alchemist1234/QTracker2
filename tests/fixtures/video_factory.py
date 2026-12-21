"""Deterministic synthetic video generation for tests and benchmarks."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np


def make_video(
    path: str | Path,
    *,
    width: int = 160,
    height: int = 120,
    frame_count: int = 5,
    fps: float = 10.0,
    fourcc: str = "MJPG",
    pattern: str = "index",
) -> Path:
    """Write a small deterministic video and return its path.

    ``pattern="index"`` stores the 1-based frame number in the whole frame
    (gray value = 20 + index * 20, clamped), making frame identity easy to
    verify after decoding. ``pattern="blobs"`` draws a few moving bright disks
    on a dark background for analysis/benchmark smoke tests.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    writer = cv2.VideoWriter(
        str(path), cv2.VideoWriter.fourcc(*fourcc), fps, (width, height)
    )
    if not writer.isOpened():
        raise RuntimeError(f"Cannot open video writer for {path} ({fourcc})")

    try:
        for index in range(frame_count):
            if pattern == "blobs":
                frame = np.full((height, width, 3), 20, dtype=np.uint8)
                for blob in range(3):
                    x = int((blob + 1) * width / 4 + index * 2) % width
                    y = int(height / 4 + blob * height / 4) % height
                    cv2.circle(frame, (x, y), max(3, min(width, height) // 30), (235, 235, 235), -1)
            else:
                value = int(min(255, 20 + (index + 1) * 20))
                frame = np.full((height, width, 3), value, dtype=np.uint8)
            writer.write(frame)
    finally:
        writer.release()
    return path
