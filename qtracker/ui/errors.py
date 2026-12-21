"""Map core/application exceptions to localized user-facing messages."""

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


def user_message(exc: BaseException) -> str:
    text = str(exc) or type(exc).__name__
    if isinstance(exc, OperationCancelled):
        return QCoreApplication.translate("errors", "操作已取消")
    if isinstance(exc, UnsupportedVideoError):
        return QCoreApplication.translate("errors", "不支持的视频格式或编码：") + text
    if isinstance(exc, SourceMissingError):
        return QCoreApplication.translate("errors", "找不到视频源文件：") + text
    if isinstance(exc, VideoOpenError):
        return QCoreApplication.translate("errors", "无法打开视频：") + text
    if isinstance(exc, DecodeError):
        return QCoreApplication.translate("errors", "视频解码失败：") + text
    if isinstance(exc, ProjectVersionError):
        return QCoreApplication.translate("errors", "项目文件版本不兼容：") + text
    if isinstance(exc, ProjectCorruptError):
        return QCoreApplication.translate("errors", "项目文件已损坏：") + text
    if isinstance(exc, ProjectError):
        return QCoreApplication.translate("errors", "项目操作失败：") + text
    if isinstance(exc, ExportError):
        return QCoreApplication.translate("errors", "导出失败：") + text
    if isinstance(exc, FrameOutOfRangeError):
        return QCoreApplication.translate("errors", "帧号超出视频范围：") + text
    if isinstance(exc, CoreValidationError):
        return QCoreApplication.translate("errors", "参数或数据无效：") + text
    if isinstance(exc, ConfigError):
        return QCoreApplication.translate("errors", "配置错误：") + text
    if isinstance(exc, QTrackerError):
        return text
    return QCoreApplication.translate("errors", "发生错误：") + text


def format_error(exc: BaseException) -> str:
    return user_message(exc)


def error_title(exc: BaseException) -> str:
    if isinstance(exc, ExportError):
        return QCoreApplication.translate("errors", "导出失败")
    if isinstance(exc, (ProjectError,)):
        return QCoreApplication.translate("errors", "项目错误")
    if isinstance(exc, (VideoOpenError, DecodeError, UnsupportedVideoError, SourceMissingError, FrameOutOfRangeError)):
        return QCoreApplication.translate("errors", "视频错误")
    if isinstance(exc, OperationCancelled):
        return QCoreApplication.translate("errors", "已取消")
    return QCoreApplication.translate("errors", "错误")


describe_error = user_message
error_message = user_message
