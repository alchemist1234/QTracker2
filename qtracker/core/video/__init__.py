"""Video access package."""

from qtracker.core.video.cache import CacheStats, CompressedCacheStats, CompressedFrameCache, FrameCache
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
from qtracker.core.video.tiff_source import TiffStackSource
from qtracker.core.video.writer import (
    ExportOptions,
    ExportResult,
    PyAVVideoWriter,
    VideoExportOptions,
    VideoWriter,
    compute_output_size,
    encoder_available,
    quality_options,
    resolve_video_codec,
)

__all__ = [
    "CacheStats",
    "CompressedCacheStats",
    "CompressedFrameCache",
    "ExportOptions",
    "ExportResult",
    "Frame",
    "FrameCache",
    "ProgressCallback",
    "PyAVSource",
    "PyAVVideoWriter",
    "TiffStackSource",
    "VideoExportOptions",
    "VideoIndex",
    "VideoSource",
    "VideoWriter",
    "apply_rotation",
    "compute_output_size",
    "create_source",
    "detect_rotation",
    "encoder_available",
    "normalize_rotation",
    "quality_options",
    "resolve_video_codec",
]
