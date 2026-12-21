"""Exception hierarchy for QTracker core."""

from __future__ import annotations


class QTrackerError(Exception):
    """Base class for all core errors."""

    def __init__(self, message: str = "", *, cause: BaseException | None = None):
        super().__init__(message)
        self.message = message
        self.cause = cause


class CoreValidationError(QTrackerError, ValueError):
    """Invalid domain data or parameters."""


class OperationCancelled(QTrackerError):
    """A cooperative cancel token was triggered."""


class DecodeError(QTrackerError):
    """Video cannot be opened or decoded."""


class VideoOpenError(DecodeError):
    """Video file does not exist or cannot be opened."""


class UnsupportedVideoError(DecodeError):
    """File/stream is not a supported video."""


class FrameOutOfRangeError(DecodeError):
    """Requested frame index is outside the video."""


class ProjectError(QTrackerError):
    """Base class for project file errors."""


class ProjectVersionError(ProjectError):
    """Project was written by a newer, unsupported schema version."""


class ProjectCorruptError(ProjectError):
    """Project file is malformed or fails integrity checks."""


class SourceMissingError(ProjectError):
    """Project source video cannot be located."""


class ConfigError(QTrackerError):
    """Application settings or preset error."""


class ExportError(QTrackerError):
    """Video/data export failure (unsupported codec, bad options, IO error)."""
