"""Exception hierarchy for QTracker core."""

from __future__ import annotations


class QTrackerError(Exception):
    """Base class for all core errors with stable machine-readable code."""

    default_code = "qtracker_error"

    def __init__(
        self,
        message: str = "",
        *,
        code: str | None = None,
        context: dict | None = None,
        cause: BaseException | None = None,
    ):
        super().__init__(message)
        self.message = message
        self.code = str(code) if code else self.default_code
        self.context = dict(context) if context else {}
        self.cause = cause

    def to_dict(self) -> dict:
        return {"code": self.code, "message": self.message, "context": dict(self.context)}


class CoreValidationError(QTrackerError, ValueError):
    """Invalid domain data or parameters."""

    default_code = "core_validation_error"


class OperationCancelled(QTrackerError):
    """A cooperative cancel token was triggered."""

    default_code = "operation_cancelled"


class DecodeError(QTrackerError):
    """Video cannot be opened or decoded."""

    default_code = "decode_error"


class VideoOpenError(DecodeError):
    """Video file does not exist or cannot be opened."""

    default_code = "video_open_error"


class UnsupportedVideoError(DecodeError):
    """File/stream is not a supported video."""

    default_code = "unsupported_video_error"


class FrameOutOfRangeError(DecodeError):
    """Requested frame index is outside the video."""

    default_code = "frame_out_of_range"


class ProjectError(QTrackerError):
    """Base class for project file errors."""

    default_code = "project_error"


class ProjectVersionError(ProjectError):
    """Project was written by a newer, unsupported schema version."""

    default_code = "project_version_too_new"


class ProjectCorruptError(ProjectError):
    """Project file is malformed or fails integrity checks."""

    default_code = "project_corrupt"


class SourceMissingError(ProjectError):
    """Project source video cannot be located."""

    default_code = "source_missing"


class ConfigError(QTrackerError):
    """Application settings or preset error."""

    default_code = "config_error"


class ExportError(QTrackerError):
    """Video/data export failure (unsupported codec, bad options, IO error)."""

    default_code = "export_error"


class UpdateError(QTrackerError):
    """Software update check/download/install failure."""

    default_code = "update_error"
