"""Helpers to open a VideoSource inside a worker thread with cancellation support."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

from qtracker.core.video.source import VideoSource, create_source

SourceFactory = Callable[[str | Path], VideoSource]


def open_source(path: str | Path, *, source_factory: SourceFactory = create_source) -> VideoSource:
    return source_factory(path)


def ensure_frame_count(
    source: VideoSource,
    *,
    cancel: threading.Event | None = None,
    progress=None,
) -> int:
    """Return an exact frame count, building the video index when required."""
    if source.meta.frame_count is not None:
        return int(source.meta.frame_count)
    index = source.ensure_index(cancel=cancel, progress=progress)
    return int(index.frame_count)
