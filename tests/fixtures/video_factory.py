"""Deterministic synthetic video generation for tests and benchmarks."""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path

import av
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
    """Write a small deterministic video with OpenCV and return its path.

    ``pattern="index"`` stores the 1-based frame number in the whole frame
    (gray value = 20 + index * 20, clamped), making frame identity easy to
    verify after decoding. ``pattern="blobs"`` draws a few moving bright disks
    on a dark background for analysis/benchmark smoke tests.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    writer = cv2.VideoWriter(
        str(path), cv2.VideoWriter_fourcc(*fourcc), fps, (width, height)
    )
    if not writer.isOpened():
        raise RuntimeError(f"Cannot open video writer for {path} ({fourcc})")

    try:
        for index in range(frame_count):
            frame = _make_frame_array(width, height, index, pattern)
            writer.write(frame)
    finally:
        writer.release()
    return path


def _make_frame_array(width: int, height: int, index: int, pattern: str) -> np.ndarray:
    if pattern == "blobs":
        frame = np.full((height, width, 3), 20, dtype=np.uint8)
        for blob in range(3):
            x = int((blob + 1) * width / 4 + index * 2) % width
            y = int(height / 4 + blob * height / 4) % height
            cv2.circle(frame, (x, y), max(3, min(width, height) // 30), (235, 235, 235), -1)
        return frame
    if pattern == "corners":
        frame = np.zeros((height, width, 3), dtype=np.uint8)
        frame[: height // 2, : width // 2] = 40
        frame[: height // 2, width // 2:] = 110
        frame[height // 2:, : width // 2] = 180
        frame[height // 2:, width // 2:] = 245
        return frame
    value = int(min(255, 20 + (index + 1) * 20))
    return np.full((height, width, 3), value, dtype=np.uint8)


def _resolve_encoder(codec: str) -> str:
    candidates = [codec]
    for fallback in ("libx264", "mpeg4"):
        if fallback not in candidates:
            candidates.append(fallback)
    for candidate in candidates:
        try:
            av.codec.Codec(candidate, "w")
            return candidate
        except Exception:
            continue
    raise RuntimeError("No usable video encoder found for synthetic PyAV fixture")


def make_av_video(
    path: str | Path,
    *,
    width: int = 160,
    height: int = 120,
    fps: Fraction | int | float = Fraction(10, 1),
    frames: int = 8,
    pattern: str = "index",
    codec: str = "libx264",
    gop_size: int = 4,
    vfr: bool = False,
    duration_pattern: list[float] | None = None,
) -> Path:
    """Write a deterministic video using PyAV (H.264/MP4 or VFR MKV).

    For ``vfr=True`` the container should be Matroska (``.mkv``); frame
    presentation timestamps vary according to ``duration_pattern`` (seconds).
    The stream uses a 1/1000 time base so timestamps are exact milliseconds.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    encoder = _resolve_encoder(codec)
    output = av.open(str(path), "w")
    try:
        stream = output.add_stream(encoder, rate=Fraction(fps))
        stream.width = width
        stream.height = height
        stream.pix_fmt = "yuv420p"
        try:
            stream.codec_context.gop_size = gop_size
        except Exception:
            pass
        if vfr:
            stream.codec_context.time_base = Fraction(1, 1000)

        durations = duration_pattern or [0.05, 0.1, 0.05, 0.2, 0.1, 0.05, 0.15, 0.1]
        current_time = 0.0
        for index in range(frames):
            frame_bgr = _make_frame_array(width, height, index, pattern)
            frame_rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
            video_frame = av.VideoFrame.from_ndarray(frame_rgb, format="rgb24")
            if vfr:
                video_frame.pts = int(round(current_time * 1000))
                video_frame.time_base = Fraction(1, 1000)
                current_time += durations[index % len(durations)]
            for packet in stream.encode(video_frame):
                output.mux(packet)
        for packet in stream.encode():
            output.mux(packet)
    finally:
        output.close()
    return path
