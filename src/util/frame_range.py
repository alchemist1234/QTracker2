"""Helpers for resolving legacy frame ranges and playback stepping."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class RangeResolution:
    """Normalized 0-based half-open frame range plus user-facing warnings."""

    start: int
    end: int
    warnings: tuple[str, ...] = ()


def resolve_legacy_range(
    start_frame: int, stop_frame: int, frame_count: int
) -> RangeResolution:
    """Resolve the legacy 1-based inclusive frame range to 0-based ``[start, end)``.

    Legacy semantics: ``start_frame`` is 1-based; ``stop_frame <= 0`` means
    "until the end". Invalid combinations are corrected with explicit warnings
    instead of silently falling back to the whole video.
    """
    if frame_count <= 0:
        return RangeResolution(0, 0, ("视频帧数无效，无法解析帧范围",))

    warnings: list[str] = []
    start = int(start_frame) if start_frame is not None else 1
    if start < 1:
        warnings.append("起始帧无效，已按第 1 帧处理")
        start = 1

    stop = int(stop_frame) if stop_frame is not None else 0
    if stop <= 0:
        stop = frame_count
    elif stop > frame_count:
        warnings.append(f"结束帧 {stop} 超出视频总帧数 {frame_count}，已截断")
        stop = frame_count

    if start > frame_count:
        warnings.append(f"起始帧 {start} 超出视频总帧数 {frame_count}，已重置为第 1 帧")
        start = 1

    if start > stop:
        warnings.append(
            f"起始帧 {start} 大于结束帧 {stop}，已调整为仅读取第 {stop} 帧"
        )
        start = stop

    return RangeResolution(start - 1, stop, tuple(warnings))


def next_loaded_frame(frame_indexes: Iterable[int], current: int) -> int | None:
    """Return the next loaded frame after ``current``, wrapping to the first one."""
    ordered = sorted(set(frame_indexes))
    if not ordered:
        return None
    for frame in ordered:
        if frame > current:
            return frame
    return ordered[0]
