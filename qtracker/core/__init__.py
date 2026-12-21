"""Core domain models and project/config storage (no Qt dependency)."""

from qtracker.core.errors import (
    ConfigError,
    CoreValidationError,
    DecodeError,
    FrameOutOfRangeError,
    OperationCancelled,
    ProjectCorruptError,
    ProjectError,
    ProjectVersionError,
    QTrackerError,
    SourceMissingError,
    UnsupportedVideoError,
    VideoOpenError,
)

__all__ = [
    "ConfigError",
    "CoreValidationError",
    "DecodeError",
    "FrameOutOfRangeError",
    "OperationCancelled",
    "ProjectCorruptError",
    "ProjectError",
    "ProjectVersionError",
    "QTrackerError",
    "SourceMissingError",
    "UnsupportedVideoError",
    "VideoOpenError",
]
