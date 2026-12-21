"""Logging setup and unhandled exception hooks."""

from __future__ import annotations

import faulthandler
import logging
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

from PySide6.QtCore import QtMsgType, qInstallMessageHandler
from PySide6.QtWidgets import QApplication, QMessageBox

from qtracker.app_paths import logs_dir

_logger = logging.getLogger(__name__)
_qt_levels = {
    QtMsgType.QtDebugMsg: logging.DEBUG,
    QtMsgType.QtInfoMsg: logging.INFO,
    QtMsgType.QtWarningMsg: logging.WARNING,
    QtMsgType.QtCriticalMsg: logging.ERROR,
    QtMsgType.QtFatalMsg: logging.CRITICAL,
}


def setup_logging(log_dir: Path | None = None, level: int = logging.INFO) -> Path:
    log_dir = Path(log_dir) if log_dir is not None else logs_dir()
    log_path = log_dir / "qtracker.log"
    root = logging.getLogger()
    root.setLevel(level)
    file_handler = None
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        resolved = log_path.resolve()
        existing = [
            h for h in root.handlers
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
        if sys.stderr is not None:
            try:
                sys.stderr.write(f"无法创建日志文件 {log_path}: {exc}\n")
            except Exception:
                pass
    formatter = logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
    if file_handler is not None:
        file_handler.setLevel(level)
        file_handler.setFormatter(formatter)
        if file_handler not in root.handlers:
            root.addHandler(file_handler)
    has_stream = any(type(h) is logging.StreamHandler for h in root.handlers)
    if not has_stream and sys.stderr is not None:
        stream_handler = logging.StreamHandler()
        stream_handler.setLevel(level)
        stream_handler.setFormatter(formatter)
        root.addHandler(stream_handler)
    return log_path


def log_unhandled_exception(exc_type, exc_value, exc_tb, context: str = "主线程") -> None:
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
            f"程序发生未处理的错误：{exc_value}\n\n详细信息已写入日志：\n{logs_dir()}",
        )
    except Exception:
        _logger.exception("显示错误对话框失败")


def install_exception_hooks(show_dialog: bool = True) -> None:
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
            args.exc_type, args.exc_value, args.exc_traceback,
            context=f"线程 {args.thread.name if args.thread else '未知'}",
        )

    def qt_message_handler(mode, context, message):
        level = _qt_levels.get(mode, logging.WARNING)
        logging.getLogger("qt").log(level, "%s", message)

    sys.excepthook = excepthook
    threading.excepthook = thread_excepthook
    qInstallMessageHandler(qt_message_handler)


_faulthandler_file = None


def enable_faulthandler(log_path: str | Path | None = None) -> bool:
    """Enable faulthandler crash traceback into a dedicated non-rotating log file (best effort)."""
    global _faulthandler_file
    if not sys.platform.startswith(("win", "darwin")) and sys.platform != "linux":
        return False
    handle = None
    try:
        if _faulthandler_file is not None:
            try:
                faulthandler.disable()
                _faulthandler_file.close()
            except Exception:
                pass
            _faulthandler_file = None
        if log_path is not None:
            path = Path(log_path).with_name("qtracker-fatal.log")
            path.parent.mkdir(parents=True, exist_ok=True)
            handle = open(path, "a", encoding="utf-8")
            faulthandler.enable(file=handle, all_threads=True)
            _faulthandler_file = handle
        else:
            faulthandler.enable(all_threads=True)
        return True
    except Exception:
        if handle is not None:
            try:
                handle.close()
            except Exception:
                pass
        _logger.debug("无法启用 faulthandler", exc_info=True)
        return False
