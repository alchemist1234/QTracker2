"""Map core/application exception codes to localized user-facing messages."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from qtracker.core.errors import (
    ConfigError,
    CoreValidationError,
    DecodeError,
    ExportError,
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


def _message_for_code(code: str, message: str) -> str | None:
    if code == "operation_cancelled":
        return QCoreApplication.translate("errors", "操作已取消")
    if code == "qtracker_error":
        return QCoreApplication.translate("errors", "发生错误：{message}").format(message=message)
    if code == "core_validation_error":
        return QCoreApplication.translate("errors", "参数或数据无效：{message}").format(message=message)
    if code == "decode_error":
        return QCoreApplication.translate("errors", "视频解码失败：{message}").format(message=message)
    if code == "video_open_error":
        return QCoreApplication.translate("errors", "无法打开视频：{message}").format(message=message)
    if code == "unsupported_video_error":
        return QCoreApplication.translate("errors", "不支持的视频格式或编码：{message}").format(message=message)
    if code == "frame_out_of_range":
        return QCoreApplication.translate("errors", "帧号超出视频范围：{message}").format(message=message)
    if code == "project_error":
        return QCoreApplication.translate("errors", "项目操作失败：{message}").format(message=message)
    if code == "project_version_too_new":
        return QCoreApplication.translate("errors", "项目文件版本不兼容：{message}").format(message=message)
    if code == "project_corrupt":
        return QCoreApplication.translate("errors", "项目文件已损坏：{message}").format(message=message)
    if code == "source_missing":
        return QCoreApplication.translate("errors", "找不到视频源文件：{message}").format(message=message)
    if code == "config_error":
        return QCoreApplication.translate("errors", "配置错误：{message}").format(message=message)
    if code == "export_error":
        return QCoreApplication.translate("errors", "导出失败：{message}").format(message=message)
    if code == "export_encoder_missing":
        return QCoreApplication.translate("errors", "缺少可用编码器：{message}").format(message=message)
    if code == "export_xlsx_unavailable":
        return QCoreApplication.translate("errors", "导出 XLSX 失败：{message}").format(message=message)
    return None


def _fallback_code(exc: BaseException) -> str:
    if isinstance(exc, OperationCancelled):
        return "operation_cancelled"
    if isinstance(exc, UnsupportedVideoError):
        return "unsupported_video_error"
    if isinstance(exc, SourceMissingError):
        return "source_missing"
    if isinstance(exc, VideoOpenError):
        return "video_open_error"
    if isinstance(exc, DecodeError):
        return "decode_error"
    if isinstance(exc, ProjectVersionError):
        return "project_version_too_new"
    if isinstance(exc, ProjectCorruptError):
        return "project_corrupt"
    if isinstance(exc, ProjectError):
        return "project_error"
    if isinstance(exc, ExportError):
        return "export_error"
    if isinstance(exc, FrameOutOfRangeError):
        return "frame_out_of_range"
    if isinstance(exc, CoreValidationError):
        return "core_validation_error"
    if isinstance(exc, ConfigError):
        return "config_error"
    if isinstance(exc, QTrackerError):
        return getattr(exc, "code", "qtracker_error") or "qtracker_error"
    return "qtracker_error"


def error_code(exc: BaseException) -> str:
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code:
        return code
    return _fallback_code(exc)


def user_message(exc: BaseException) -> str:
    message = str(exc) or type(exc).__name__
    result = _message_for_code(error_code(exc), message)
    if result is not None:
        return result
    return QCoreApplication.translate("errors", "发生错误：{message}").format(message=message)


def format_error(exc: BaseException) -> str:
    return user_message(exc)


def error_title(exc: BaseException) -> str:
    code = error_code(exc)
    if code == "operation_cancelled":
        return QCoreApplication.translate("errors", "已取消")
    if code in ("export_error", "export_encoder_missing", "export_xlsx_unavailable"):
        return QCoreApplication.translate("errors", "导出失败")
    if code in ("project_error", "project_version_too_new", "project_corrupt", "source_missing"):
        return QCoreApplication.translate("errors", "项目错误")
    if code in (
        "decode_error",
        "video_open_error",
        "unsupported_video_error",
        "frame_out_of_range",
    ):
        return QCoreApplication.translate("errors", "视频错误")
    return QCoreApplication.translate("errors", "错误")


describe_error = user_message
error_message = user_message
