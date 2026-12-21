"""Logging setup and unhandled exception hooks."""

from __future__ import annotations

import logging
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

from PySide6.QtCore import QtMsgType, qInstallMessageHandler
from PySide6.QtWidgets import QApplication, QMessageBox

from src.util.app_paths import app_log_dir

_logger = logging.getLogger(__name__)
_qt_levels = {
    QtMsgType.QtDebugMsg: logging.DEBUG,
    QtMsgType.QtInfoMsg: logging.INFO,
    QtMsgType.QtWarningMsg: logging.WARNING,
    QtMsgType.QtCriticalMsg: logging.ERROR,
    QtMsgType.QtFatalMsg: logging.CRITICAL,
}


def setup_logging(log_dir: Path | None = None, level: int = logging.INFO) -> Path:
    """Configure rotating file logging and a stderr handler.

    Returns the path of the active log file. If the log directory is not
    writable, logging falls back to stderr and the intended path is returned
    for diagnostics.
    """
    log_dir = Path(log_dir) if log_dir is not None else app_log_dir()
    log_path = log_dir / "qtracker.log"
    root = logging.getLogger()
    root.setLevel(level)

    file_handler = None
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        resolved = log_path.resolve()
        existing = [
            h
            for h in root.handlers
            if isinstance(h, RotatingFileHandler)
            and Path(h.baseFilename).resolve() == resolved
        ]
        if existing:
            file_handler = existing[0]
        else:
            file_handler = RotatingFileHandler(
                log_path, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
            )
    except OSError as exc:
        sys.stderr.write(f"无法创建日志文件 {log_path}: {exc}\n")

    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s [%(name)s] %(message)s"
    )
    if file_handler is not None:
        file_handler.setLevel(level)
        file_handler.setFormatter(formatter)
        if file_handler not in root.handlers:
            root.addHandler(file_handler)

    has_stream = any(
        type(h) is logging.StreamHandler for h in root.handlers
    )
    if not has_stream:
        stream_handler = logging.StreamHandler()
        stream_handler.setLevel(level)
        stream_handler.setFormatter(formatter)
        root.addHandler(stream_handler)
    return log_path


def log_unhandled_exception(exc_type, exc_value, exc_tb, context: str = "主线程") -> None:
    """Write an unhandled exception with traceback to the logger."""
    if issubclass(exc_type, KeyboardInterrupt):
        return
    logging.getLogger("qtracker.unhandled").error(
        "未捕获异常（%s）", context, exc_info=(exc_type, exc_value, exc_tb)
    )


def _show_exception_dialog(exc_value: BaseException) -> None:
    app = QApplication.instance()
    if app is None:
        return
    try:
        QMessageBox.warning(
            None,
            "未处理的错误",
            f"程序发生未处理的错误：{exc_value}\n\n详细信息已写入日志：\n{app_log_dir()}",
        )
    except Exception:  # pragma: no cover - defensive: never crash in the hook
        _logger.exception("显示错误对话框失败")


def install_exception_hooks(show_dialog: bool = True) -> None:
    """Install sys/threading exception hooks and a Qt message handler."""

    def excepthook(exc_type, exc_value, exc_tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        log_unhandled_exception(exc_type, exc_value, exc_tb, context="主线程")
        if show_dialog:
            _show_exception_dialog(exc_value)
        else:
            sys.__excepthook__(exc_type, exc_value, exc_tb)

    def thread_excepthook(args):
        if issubclass(args.exc_type, SystemExit):
            return
        log_unhandled_exception(
            args.exc_type,
            args.exc_value,
            args.exc_traceback,
            context=f"线程 {args.thread.name if args.thread else '未知'}",
        )

    def qt_message_handler(mode, context, message):
        level = _qt_levels.get(mode, logging.WARNING)
        logging.getLogger("qt").log(level, "%s", message)

    sys.excepthook = excepthook
    threading.excepthook = thread_excepthook
    qInstallMessageHandler(qt_message_handler)
