"""Video access package."""

from qtracker.core.video.cache import CacheStats, FrameCache
from qtracker.core.video.pyav_source import (
    PyAVSource,
    apply_rotation,
    detect_rotation,
    normalize_rotation,
)
from qtracker.core.video.source import (
    Frame,
    ProgressCallback,
    VideoIndex,
    VideoSource,
    create_source,
)

__all__ = [
    "CacheStats",
    "Frame",
    "FrameCache",
    "ProgressCallback",
    "PyAVSource",
    "VideoIndex",
    "VideoSource",
    "apply_rotation",
    "create_source",
    "detect_rotation",
    "normalize_rotation",
]
