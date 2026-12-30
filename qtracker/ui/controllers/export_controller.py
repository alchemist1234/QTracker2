"""Background video/data export submission and completion tracking."""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from qtracker.core.config import ExportDefaults
from qtracker.core.config.store import save_app_settings
from qtracker.core.errors import QTrackerError
from qtracker.core.io.export import DataExportFormat, DataExportOptions, export_metrics_data
from qtracker.core.video.writer import VideoExportOptions
from qtracker.engine import export_runner
from qtracker.engine.tasks import TaskConflictError, TaskManager, TaskSnapshot, TaskState
from qtracker.ui.errors import user_message

logger = logging.getLogger(__name__)


class ExportController(QObject):
    sig_export_started = Signal(str)
    sig_export_finished = Signal(str, object)
    sig_export_failed = Signal(str, str)
    sig_export_cancelled = Signal(str)
    sig_toast = Signal(str, str)

    def __init__(
        self,
        task_manager: TaskManager,
        document_controller=None,
        parent: QObject | None = None,
        *,
        app_settings_path: Path | None = None,
        save_settings_callback=None,
    ):
        super().__init__(parent)
        self._task_manager = task_manager
        self._document_controller = document_controller
        self._app_settings_path = Path(app_settings_path) if app_settings_path else None
        self._save_settings_callback = save_settings_callback
        self._video_task_id: str | None = None
        self._data_task_id: str | None = None
        self._titles: dict[str, str] = {}

    @property
    def active_video_task_id(self) -> str | None:
        return self._video_task_id

    @property
    def active_data_task_id(self) -> str | None:
        return self._data_task_id

    def is_video_exporting(self) -> bool:
        return self._video_task_id is not None

    def is_data_exporting(self) -> bool:
        return self._data_task_id is not None

    def _settings(self):
        if self._document_controller is not None:
            return getattr(self._document_controller, "app_settings", None)
        return None

    def _persist_settings(self) -> None:
        settings = self._settings()
        if settings is None:
            return
        if self._save_settings_callback is not None:
            try:
                self._save_settings_callback()
                return
            except Exception:
                logger.debug("保存导出默认设置回调失败", exc_info=True)
        if self._app_settings_path is not None:
            try:
                save_app_settings(self._app_settings_path, settings)
            except Exception:
                logger.warning("保存应用设置失败", exc_info=True)

    def _remember_video_defaults(self, options: VideoExportOptions) -> None:
        settings = self._settings()
        if settings is None:
            return
        suffix = Path(options.output_path).suffix.lower().lstrip(".")
        video_format = suffix if suffix in ("mp4", "mov", "avi", "webm") else settings.export_defaults.video_format
        quality = (
            options.quality if options.quality in ("high", "medium", "low") else settings.export_defaults.video_quality
        )
        settings.export_defaults = ExportDefaults(
            video_format=video_format,
            video_quality=quality,
            include_overlay=bool(options.render_overlay),
            use_crop=options.crop is not None,
            data_format=settings.export_defaults.data_format,
            include_summary=settings.export_defaults.include_summary,
        )
        self._persist_settings()

    def _remember_data_defaults(self, options: DataExportOptions) -> None:
        settings = self._settings()
        if settings is None:
            return
        settings.export_defaults = ExportDefaults(
            video_format=settings.export_defaults.video_format,
            video_quality=settings.export_defaults.video_quality,
            include_overlay=settings.export_defaults.include_overlay,
            use_crop=settings.export_defaults.use_crop,
            data_format=options.fmt.value,
            include_summary=bool(options.include_summary),
        )
        self._persist_settings()

    def submit_video_export(self, options: VideoExportOptions, *, title: str | None = None) -> str | None:
        if not isinstance(options, VideoExportOptions):
            self.sig_export_failed.emit("video", "无效的视频导出参数")
            return None
        localized_title = self.tr(title) if title else self.tr("导出视频")
        if self._video_task_id is not None:
            snapshot = self._task_manager.get(self._video_task_id)
            if snapshot is not None and snapshot.state not in (
                TaskState.SUCCEEDED,
                TaskState.FAILED,
                TaskState.CANCELLED,
            ):
                self.sig_export_failed.emit("video", "已有视频导出任务正在运行")
                return None
            self._video_task_id = None
        try:
            task_id = self._task_manager.submit(
                "export_video",
                localized_title,
                lambda ctx, opts=options: export_runner.export_video(ctx, opts),
                exclusive_key="export_video",
                on_success=lambda result, tid=localized_title: self._on_success("video", result, tid),
                on_finish=lambda snapshot: self._on_finish("video", snapshot),
            )
        except TaskConflictError as exc:
            self.sig_export_failed.emit("video", str(exc))
            return None
        except Exception as exc:
            logger.exception("提交视频导出失败")
            message = user_message(exc) if isinstance(exc, QTrackerError) else str(exc)
            self.sig_export_failed.emit("video", message)
            return None
        self._video_task_id = task_id
        self._titles[task_id] = localized_title
        self._remember_video_defaults(options)
        self.sig_export_started.emit("video")
        return task_id

    def submit_data_export(self, *args, **kwargs):
        """Submit a data export.

        Supported forms:
          submit_data_export(track_set, timebase, calibration, options)
          submit_data_export(track_ids, fmt, include_summary, output_path)  (with document_controller)
        """
        options: DataExportOptions | None = None
        document_controller = self._document_controller
        if args and hasattr(args[0], "to_csr"):
            track_set = args[0]
            timebase = args[1] if len(args) > 1 else kwargs.get("timebase")
            calibration = args[2] if len(args) > 2 else kwargs.get("calibration")
            options = args[3] if len(args) > 3 else kwargs.get("options")
        else:
            if document_controller is None or document_controller.document is None:
                self.sig_export_failed.emit("data", "没有打开的文档")
                return None
            track_ids_or_scope = args[0] if len(args) > 0 else kwargs.get("scope_ids", kwargs.get("track_ids"))
            fmt = args[1] if len(args) > 1 else kwargs.get("fmt")
            include_summary = args[2] if len(args) > 2 else kwargs.get("include_summary", True)
            output_path = args[3] if len(args) > 3 else kwargs.get("output_path", kwargs.get("path"))
            if isinstance(fmt, (DataExportFormat, str)):
                fmt_val = fmt
            else:
                fmt_val = getattr(document_controller.app_settings.export_defaults, "data_format", "csv")
            track_ids = None
            if track_ids_or_scope is not None:
                track_ids = tuple(int(i) for i in track_ids_or_scope)
            try:
                options = DataExportOptions(
                    output_path=Path(output_path),
                    fmt=fmt_val,
                    track_ids=track_ids,
                    include_summary=bool(include_summary),
                )
            except Exception as exc:
                self.sig_export_failed.emit("data", str(exc))
                return None
            track_set = document_controller.document.data.tracks
            timebase = document_controller.timebase
            calibration = document_controller.document.data.calibration
        if not isinstance(options, DataExportOptions):
            self.sig_export_failed.emit("data", "无效的数据导出参数")
            return None
        if timebase is None:
            self.sig_export_failed.emit("data", "缺少时间轴信息")
            return None
        if self._data_task_id is not None:
            snapshot = self._task_manager.get(self._data_task_id)
            if snapshot is not None and snapshot.state not in (
                TaskState.SUCCEEDED,
                TaskState.FAILED,
                TaskState.CANCELLED,
            ):
                self.sig_export_failed.emit("data", "已有数据导出任务正在运行")
                return None
            self._data_task_id = None
        track_copy = track_set.copy()
        data_title = self.tr("导出数据")
        try:
            task_id = self._task_manager.submit(
                "export_data",
                data_title,
                lambda ctx, ts=track_copy, tb=timebase, cal=calibration, opts=options: export_metrics_data(
                    ctx, track_set=ts, timebase=tb, calibration=cal, options=opts
                ),
                exclusive_key="export_data",
                on_success=lambda result, t=data_title: self._on_success("data", result, t),
                on_finish=lambda snapshot: self._on_finish("data", snapshot),
            )
        except TaskConflictError as exc:
            self.sig_export_failed.emit("data", str(exc))
            return None
        except Exception as exc:
            logger.exception("提交数据导出失败")
            message = user_message(exc) if isinstance(exc, QTrackerError) else str(exc)
            self.sig_export_failed.emit("data", message)
            return None
        self._data_task_id = task_id
        self._remember_data_defaults(options)
        self.sig_export_started.emit("data")
        return task_id

    def _on_success(self, kind: str, result, title: str) -> None:
        self.sig_export_finished.emit(kind, result)
        self.sig_toast.emit("success", f"{title}完成：{result.output_path}")

    def _on_finish(self, kind: str, snapshot: TaskSnapshot) -> None:
        if kind == "video" and snapshot.id == self._video_task_id:
            self._video_task_id = None
        elif kind == "data" and snapshot.id == self._data_task_id:
            self._data_task_id = None
        if snapshot.state == TaskState.CANCELLED:
            self.sig_export_cancelled.emit(kind)
            self.sig_toast.emit("info", "导出已取消")
        elif snapshot.state == TaskState.FAILED:
            self.sig_export_failed.emit(kind, snapshot.error or "导出失败")

    def cancel_video_export(self) -> None:
        if self._video_task_id is not None:
            self._task_manager.cancel(self._video_task_id)

    def cancel_data_export(self) -> None:
        if self._data_task_id is not None:
            self._task_manager.cancel(self._data_task_id)

    def cancel_all(self) -> None:
        self.cancel_video_export()
        self.cancel_data_export()
