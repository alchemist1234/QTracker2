"""Document lifecycle, undo stack, analysis, autosave and recovery controller."""

from __future__ import annotations

import contextlib
import logging
import uuid
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from enum import Enum, StrEnum
from fractions import Fraction
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QUndoStack
from PySide6.QtWidgets import QFileDialog, QMessageBox

from qtracker import __version__, app_paths
from qtracker.core.config import (
    AppSettings,
    Preset,
    RecentEntry,
    list_presets,
    load_app_settings,
    load_preset,
    save_app_settings,
)
from qtracker.core.detection.autotune import AutoTuneResult, SampleBox
from qtracker.core.errors import QTrackerError
from qtracker.core.io.export import DataExportFormat, DataExportOptions
from qtracker.core.models import ROI, Calibration, FrameRange, TrackSet, VideoMeta
from qtracker.core.params import AnalysisParams, DisplaySettings
from qtracker.core.project import (
    AutosaveInfo,
    Document,
    LoadedProject,
    ProjectData,
    SourceStatus,
    autosave_path,
    load_project,
    remove_autosave,
    save_project,
    scan_autosaves,
    write_autosave,
)
from qtracker.core.render import ViewState, build_display_list
from qtracker.core.timebase import TimeBase
from qtracker.core.video.writer import VideoExportOptions
from qtracker.engine.analysis_runner import run_analysis, run_autotune, sample_autotune_indices
from qtracker.engine.frame_provider import FrameProvider
from qtracker.engine.tasks import TaskManager, TaskSnapshot, TaskState
from qtracker.render import resolve_fonts
from qtracker.ui.commands import (
    DeleteObservationsCommand,
    DeleteTrackCommand,
    InterpolateGapCommand,
    MergeTracksCommand,
    RelabelTrackCommand,
    ReplaceTracksCommand,
    SetObservationCommand,
    SplitTrackCommand,
)
from qtracker.ui.controllers.export_controller import ExportController
from qtracker.ui.controllers.metrics_controller import MetricsController
from qtracker.ui.controllers.preview_controller import PreviewController
from qtracker.ui.errors import error_title, user_message

logger = logging.getLogger(__name__)
_UNSET = object()


class DocumentMode(StrEnum):
    NORMAL = "normal"
    READ_ONLY = "read_only"
    SOURCE_MISSING = "source_missing"


class _ReadOnlyModeValue(str):
    """String value compatible with both ``read_only`` and ``source_missing``."""

    def __new__(cls):
        return super().__new__(cls, "source_missing")

    def __eq__(self, other):
        if isinstance(other, Enum):
            other = other.value
        if other in ("read_only", "source_missing"):
            return True
        return super().__eq__(other)

    def __ne__(self, other):
        return not self.__eq__(other)

    __hash__ = str.__hash__


_READ_ONLY_MODE = _ReadOnlyModeValue()


class DocumentController(QObject):
    sig_document_changed = Signal()
    sig_dirty_changed = Signal(bool)
    sig_tracks_changed = Signal()
    sig_frame_changed = Signal(int)
    sig_selection_changed = Signal(object)
    sig_filter_changed = Signal(object)
    sig_display_changed = Signal()
    sig_calibration_changed = Signal()
    sig_params_changed = Signal()
    sig_roi_changed = Signal()
    sig_undo_state_changed = Signal(bool, bool)
    sig_busy_changed = Signal(bool)
    sig_toast = Signal(str, str)
    sig_error = Signal(str, str)

    # extra signals used by the new UI
    sig_meta_changed = Signal()
    sig_frame_ready = Signal(int, int, object)
    sig_frame_failed = Signal(int, int, str)
    sig_preview_ready = Signal(object)
    sig_preview_failed = Signal(str)
    sig_preview_cleared = Signal()
    sig_preview_busy = Signal(bool)
    sig_metrics_updated = Signal(object)
    sig_motion_updated = Signal(object)
    sig_metrics_calculating_changed = Signal(bool)
    sig_analysis_state_changed = Signal(bool)
    sig_analysis_finished = Signal(bool, str)
    sig_export_finished = Signal(str, object)
    sig_frame_range_changed = Signal()
    sig_autotune_state_changed = Signal(bool)
    sig_autotune_finished = Signal(object)
    sig_autotune_failed = Signal(str)
    sig_autotune_undone = Signal()

    def __init__(
        self,
        task_manager: TaskManager | None = None,
        frame_provider: FrameProvider | None = None,
        parent: QObject | None = None,
        *,
        app_settings: AppSettings | None = None,
        app_settings_path: str | Path | None = None,
        settings_path: str | Path | None = None,
        autosave_dir: str | Path | None = None,
        presets_dir: str | Path | None = None,
        bundled_presets_dir: str | Path | None = None,
        save_settings: bool = True,
        dialog_parent=None,
    ):
        super().__init__(parent)
        if app_settings_path is None and settings_path is not None:
            app_settings_path = settings_path
        if task_manager is not None and not isinstance(task_manager, TaskManager) and isinstance(task_manager, QObject):
            if parent is None:
                parent = task_manager
            task_manager = None
        self._owns_task_manager = task_manager is None
        self.task_manager = task_manager if task_manager is not None else TaskManager(parent=self)
        self.frame_provider = (
            frame_provider if frame_provider is not None else FrameProvider(task_manager=self.task_manager, parent=self)
        )
        if app_settings is None:
            self.app_settings_path: Path | None = (
                Path(app_settings_path) if app_settings_path is not None else app_paths.settings_file()
            )
            self.app_settings = load_app_settings(self.app_settings_path)
            self._persist_settings_enabled = bool(save_settings)
        else:
            self.app_settings_path = Path(app_settings_path) if app_settings_path is not None else None
            self.app_settings = app_settings
            self._persist_settings_enabled = bool(save_settings and self.app_settings_path is not None)
        self._autosave_dir = Path(autosave_dir) if autosave_dir is not None else app_paths.autosave_dir()
        self._presets_dir = Path(presets_dir) if presets_dir is not None else app_paths.presets_dir()
        self._bundled_presets_dir = (
            Path(bundled_presets_dir) if bundled_presets_dir is not None else app_paths.bundled_presets_dir()
        )
        self.dialog_parent = dialog_parent
        self.source_locate_handler: Callable[[LoadedProject], tuple[str, Path | None] | None] | None = None
        self.confirm_reanalysis: Callable[[], bool] | None = None
        self._thumbnail_provider: Callable[[], bytes | None] | None = None

        self.document: Document | None = None
        self.undo_stack = QUndoStack(self)
        self.undo_stack.setUndoLimit(200)
        self.selection: frozenset[int] = frozenset()
        self.filter_ids: frozenset[int] | None = None
        self.current_frame: int = 0
        self.mode: str = DocumentMode.NORMAL.value
        self.source_missing: bool = False
        self.timebase: TimeBase | None = None
        self._non_undo_dirty = False
        self._last_dirty_emitted = False
        self._analysis_task_id: str | None = None
        self._analysis_seq = 0
        self._analysis_doc_ref = None
        self._auto_analyze_pending = False
        self._autotune_task_id: str | None = None
        self._autotune_seq = 0
        self._autotune_doc_ref = None
        self._auto_tune_pending = False
        self._applying_autotune = False
        self._params_before_autotune: AnalysisParams | None = None
        self._last_autotune_result: AutoTuneResult | None = None
        self._session_id = uuid.uuid4().hex[:12]
        self._autosave_task_id: str | None = None
        self._last_autosave_path: Path | None = None
        self._recovery_path: Path | None = None
        self._autosave_failure_notified = False

        self.undo_stack.indexChanged.connect(self._on_undo_index_changed)
        self.undo_stack.cleanChanged.connect(self._on_undo_clean_changed)
        self.undo_stack.canUndoChanged.connect(self._on_undo_can_changed)
        self.undo_stack.canRedoChanged.connect(self._on_undo_can_changed)

        self.preview_controller = PreviewController(self.task_manager, self, debounce_ms=150)
        self.metrics_controller = MetricsController(self.task_manager, self, debounce_ms=200)
        self.export_controller = ExportController(
            self.task_manager,
            self,
            app_settings_path=self.app_settings_path,
            save_settings_callback=self._save_app_settings,
        )
        self.preview = self.preview_controller
        self.metrics = self.metrics_controller
        self.preview_controller.sig_preview_ready.connect(self.sig_preview_ready)
        self.preview_controller.sig_preview_failed.connect(self._on_preview_failed)
        self.preview_controller.sig_preview_cleared.connect(self.sig_preview_cleared)
        self.preview_controller.sig_preview_busy.connect(self.sig_preview_busy)
        self.metrics_controller.sig_metrics_updated.connect(self.sig_metrics_updated)
        self.metrics_controller.sig_motion_updated.connect(self.sig_motion_updated)
        self.metrics_controller.sig_calculating_changed.connect(self.sig_metrics_calculating_changed)
        self.metrics_controller.sig_error.connect(lambda msg: self.sig_toast.emit("error", msg))
        self.export_controller.sig_toast.connect(self.sig_toast)
        self.export_controller.sig_export_finished.connect(self.sig_export_finished)
        self.export_controller.sig_export_failed.connect(lambda kind, msg: self.sig_error.emit("导出失败", msg))

        self.frame_provider.sig_meta_updated.connect(self._on_provider_meta_updated)
        self.frame_provider.sig_frame_ready.connect(self._on_provider_frame_ready)
        self.frame_provider.sig_frame_failed.connect(self._on_provider_frame_failed)

        self.autosave_timer = QTimer(self)
        self._autosave_timer = self.autosave_timer
        self._update_autosave_timer()
        self.autosave_timer.timeout.connect(self._autosave_tick)
        self.autosave_timer.start()

    def _emit_error(self, title: str, exc: BaseException) -> None:
        if isinstance(exc, QTrackerError):
            self.sig_error.emit(error_title(exc), user_message(exc))
            return
        self.sig_error.emit(title, str(exc))

    # ----- settings / helpers -------------------------------------------
    def set_thumbnail_provider(self, provider: Callable[[], bytes | None] | None) -> None:
        self._thumbnail_provider = provider

    def _save_app_settings(self) -> None:
        if not self._persist_settings_enabled or self.app_settings_path is None:
            return
        try:
            save_app_settings(self.app_settings_path, self.app_settings)
        except Exception:
            logger.warning("保存应用设置失败", exc_info=True)

    def _update_autosave_timer(self) -> None:
        interval_ms = max(1, int(self.app_settings.autosave_interval_s)) * 1000
        if hasattr(self, "autosave_timer"):
            self.autosave_timer.setInterval(interval_ms)

    def reload_app_settings(self, settings: AppSettings) -> None:
        self.app_settings = settings
        self._update_autosave_timer()
        if hasattr(self.frame_provider, "set_cache_budget"):
            try:
                self.frame_provider.set_cache_budget(settings.cache_budget_mb)
            except Exception:
                logger.debug("更新缓存预算失败", exc_info=True)

    def _default_preset(self) -> Preset:
        slug = getattr(self.app_settings, "default_preset", "default") or "default"
        try:
            infos = list_presets(self._presets_dir, self._bundled_presets_dir)
        except Exception:
            infos = []
        chosen = next((info for info in infos if info.slug == slug), None)
        if chosen is None:
            chosen = next((info for info in infos if info.slug == "default"), None)
        if chosen is None and infos:
            chosen = infos[0]
        if chosen is not None:
            try:
                return load_preset(chosen.path)
            except Exception:
                logger.warning("加载默认预设失败: %s", chosen.path, exc_info=True)
        return Preset(name="default", analysis=AnalysisParams(), display=DisplaySettings())

    def _make_timebase(self, meta: VideoMeta, calibration: Calibration, index=None) -> TimeBase | None:
        try:
            if calibration.fps_override is not None or meta.fps > 0:
                return TimeBase(meta, index=index, fps_override=calibration.fps_override)
            return TimeBase(meta, index=index, fps_override=Fraction(1, 1))
        except Exception:
            return None

    def _update_timebase(self, index=None) -> None:
        doc = self.document
        if doc is None:
            self.timebase = None
            return
        if index is None and not self.is_read_only:
            try:
                provider_index = self.frame_provider.index
                provider_path = self.frame_provider.source_path
                if (
                    provider_path is not None
                    and doc.data.source_path is not None
                    and Path(provider_path).resolve() == Path(doc.data.source_path).resolve()
                ):
                    index = provider_index
            except Exception:
                index = None
        self.timebase = self._make_timebase(doc.data.source_meta, doc.data.calibration, index)

    def _schedule_metrics(self, *, schedule: bool = True, debounce_ms: int | None = None) -> None:
        doc = self.document
        if doc is None or self.timebase is None:
            self.metrics_controller.set_inputs(None, None, None, schedule=False)
            return
        try:
            token = (
                id(doc),
                doc.data.tracks.revision,
                doc.data.calibration,
                self.timebase.fps,
                self.timebase.is_vfr,
                self.timebase.meta.width,
                self.timebase.meta.height,
            )
        except Exception:
            token = None
        self.metrics_controller.set_inputs(
            doc.data.tracks,
            self.timebase,
            doc.data.calibration,
            token=token,
            schedule=schedule,
            debounce_ms=debounce_ms,
        )

    def _update_preview_state(self, *, cancel_first: bool = False) -> None:
        doc = self.document
        if cancel_first:
            self.preview_controller.cancel()
        if (
            doc is None
            or self.is_read_only
            or self.is_analyzing
            or doc.data.source_path is None
            or not getattr(self.app_settings, "auto_preview", True)
        ):
            if not cancel_first:
                self.preview_controller.cancel()
            return
        self.request_preview()

    def request_preview(self) -> None:
        doc = self.document
        if doc is None or self.is_read_only or self.is_analyzing or doc.data.source_path is None:
            return
        if not getattr(self.app_settings, "auto_preview", True) and not getattr(self, "_force_preview", False):
            # explicit request_preview() still runs; auto scheduling checks the setting
            pass
        try:
            params = doc.effective_analysis_params().model_copy(deep=True)
            params.validate_for_meta(doc.data.source_meta)
        except Exception as exc:
            self.preview_controller.cancel()
            self.sig_preview_failed.emit(user_message(exc) if isinstance(exc, QTrackerError) else str(exc))
            return
        token = (id(doc), self.current_frame, doc.revision, self.timebase.fps if self.timebase else None)
        self.preview_controller.request_preview(
            self.current_frame,
            params,
            source_path=doc.data.source_path,
            token=token,
            include_mask=True,
        )

    def _on_preview_failed(self, message: str) -> None:
        self.sig_preview_failed.emit(message)

    def _persist_failure(self, exc: Exception) -> None:
        logger.warning("自动保存失败: %s", exc)

    # ----- properties / dirty -------------------------------------------
    @property
    def dirty(self) -> bool:
        if self.document is None:
            return False
        try:
            clean = self.undo_stack.isClean()
        except RuntimeError:
            clean = True
        return bool(self._non_undo_dirty or not clean)

    @property
    def is_read_only(self) -> bool:
        return self.mode != DocumentMode.NORMAL.value

    @property
    def read_only(self) -> bool:
        return self.is_read_only

    @property
    def is_analyzing(self) -> bool:
        return self._analysis_task_id is not None

    @property
    def analysis_task_id(self) -> str | None:
        return self._analysis_task_id

    @property
    def is_autotuning(self) -> bool:
        return self._autotune_task_id is not None

    @property
    def can_undo_autotune(self) -> bool:
        return self._params_before_autotune is not None

    @property
    def last_autotune_result(self) -> AutoTuneResult | None:
        return self._last_autotune_result

    @property
    def meta_ready(self) -> bool:
        doc = self.document
        if doc is None:
            return False
        if self.is_read_only:
            return doc.data.source_meta.frame_count is not None and doc.data.source_meta.frame_count > 0
        return doc.data.source_meta.frame_count is not None and doc.data.source_meta.frame_count > 0

    @property
    def frame_count(self) -> int:
        doc = self.document
        if doc is None or doc.data.source_meta.frame_count is None:
            return 0
        return int(doc.data.source_meta.frame_count)

    @property
    def can_undo(self) -> bool:
        return self.undo_stack.canUndo()

    @property
    def can_redo(self) -> bool:
        return self.undo_stack.canRedo()

    def _on_undo_clean_changed(self, _clean=False) -> None:
        try:
            self._update_dirty()
        except RuntimeError:
            return

    def _on_undo_can_changed(self, _can=False) -> None:
        try:
            self._emit_undo_state()
        except RuntimeError:
            return

    def _emit_undo_state(self) -> None:
        try:
            can_undo = bool(self.undo_stack.canUndo())
            can_redo = bool(self.undo_stack.canRedo())
            self.sig_undo_state_changed.emit(can_undo, can_redo)
        except RuntimeError:
            return

    def _update_dirty(self) -> None:
        dirty = self.dirty
        if self.document is not None:
            self.document.dirty = dirty
        if dirty != self._last_dirty_emitted:
            self._last_dirty_emitted = dirty
            with contextlib.suppress(RuntimeError):
                self.sig_dirty_changed.emit(dirty)

    def _mark_non_undo_dirty(self) -> None:
        self._non_undo_dirty = True
        if self.document is not None:
            self.document.touch()
        self._update_dirty()

    def _on_undo_index_changed(self, _index: int) -> None:
        try:
            self.undo_stack.canUndo()
        except RuntimeError:
            return
        doc = self.document
        if doc is not None:
            doc.touch()
            valid_ids = set(doc.data.tracks.ids())
            new_sel = frozenset(tid for tid in self.selection if tid in valid_ids)
            if new_sel != self.selection:
                self.selection = new_sel
                self.sig_selection_changed.emit(self.selection)
            self.sig_tracks_changed.emit()
            self._schedule_metrics()
            if self.is_analyzing:
                self.preview_controller.cancel()
            else:
                self._update_preview_state()
        self._emit_undo_state()
        self._update_dirty()

    def _on_undo_stack_error(self, title: str, exc: Exception) -> None:
        self._emit_error(title, exc)

    # ----- recent / recovery --------------------------------------------
    def _update_recent(self, kind: str, path: Path) -> None:
        attr = "recent_projects" if kind == "project" else "recent_videos"
        entries = list(getattr(self.app_settings, attr, []))
        absolute = str(Path(path).resolve())
        entries = [entry for entry in entries if str(Path(entry.path).resolve()) != absolute] if entries else []
        entries.insert(
            0,
            RecentEntry(
                path=absolute,
                name=Path(path).name,
                opened_at=datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
                source_exists=Path(path).exists(),
            ),
        )
        setattr(self.app_settings, attr, entries[:10])
        self._save_app_settings()

    def remove_recent(self, kind: str, path: str | Path) -> None:
        attr = "recent_projects" if kind == "project" else "recent_videos"
        entries = list(getattr(self.app_settings, attr, []))
        absolute = str(Path(path).resolve())
        entries = [entry for entry in entries if str(Path(entry.path).resolve()) != absolute]
        setattr(self.app_settings, attr, entries)
        self._save_app_settings()

    def scan_recovery_files(self) -> list[AutosaveInfo]:
        return scan_autosaves(self._autosave_dir)

    def discard_recovery(self, path: str | Path) -> bool:
        return remove_autosave(path)

    def recover_autosave(self, path: str | Path, original_path: str | Path | None = None) -> bool:
        recovery = Path(path)
        if original_path is not None:
            return self.open_project(original_path, recovery_path=recovery)
        return self.open_project(recovery)

    def _autosave_files_for_document(self, doc: Document) -> list[Path]:
        paths: list[Path] = []
        if doc.path is not None:
            paths.append(autosave_path(self._autosave_dir, doc.path))
        if self._recovery_path is not None:
            paths.append(self._recovery_path)
        if doc.path is None and self._last_autosave_path is not None:
            paths.append(self._last_autosave_path)
        return list(dict.fromkeys(paths))

    def _remove_document_autosaves(self, doc: Document) -> None:
        for path in self._autosave_files_for_document(doc):
            remove_autosave(path)
        if doc.path is None:
            remove_autosave(autosave_path(self._autosave_dir, None, session_id=self._session_id))

    # ----- task cancellation helper -------------------------------------
    def _cancel_all_tasks(self, wait_ms: int = 2000) -> None:
        had_analysis = self._analysis_task_id is not None
        had_autotune = self._autotune_task_id is not None
        with contextlib.suppress(Exception):
            self.preview_controller.cancel()
        with contextlib.suppress(Exception):
            self.metrics_controller.clear()
        with contextlib.suppress(Exception):
            self.export_controller.cancel_all()
        try:
            self.task_manager.cancel_all(wait_ms=wait_ms)
        except Exception:
            logger.debug("取消后台任务失败", exc_info=True)
        self._analysis_task_id = None
        self._analysis_doc_ref = None
        self._autosave_task_id = None
        self._autotune_task_id = None
        self._autotune_doc_ref = None
        self._analysis_seq += 1
        self._autotune_seq += 1
        self._auto_analyze_pending = False
        self._auto_tune_pending = False
        if had_analysis:
            with contextlib.suppress(RuntimeError):
                self.sig_analysis_state_changed.emit(False)
        if had_autotune:
            with contextlib.suppress(RuntimeError):
                self.sig_autotune_state_changed.emit(False)

    # ----- lifecycle -----------------------------------------------------
    def new_document(self) -> None:
        self.close_document()

    def close_document(self) -> None:
        if self.document is not None:
            self._cancel_all_tasks(wait_ms=1000)
        try:
            if hasattr(self.frame_provider, "clear"):
                self.frame_provider.clear()
        except Exception:
            logger.debug("清理 FrameProvider 失败", exc_info=True)
        self.document = None
        self.timebase = None
        self.selection = frozenset()
        self.filter_ids = None
        self.current_frame = 0
        self.mode = DocumentMode.NORMAL.value
        self.source_missing = False
        self._non_undo_dirty = False
        self._last_dirty_emitted = False
        self._recovery_path = None
        self._last_autosave_path = None
        self._auto_analyze_pending = False
        self._auto_tune_pending = False
        self._autotune_task_id = None
        self._autotune_doc_ref = None
        self._params_before_autotune = None
        self._last_autotune_result = None
        self.undo_stack.clear()
        self.preview_controller.cancel()
        self.metrics_controller.clear()
        self.sig_selection_changed.emit(self.selection)
        self.sig_filter_changed.emit(None)
        self.sig_frame_changed.emit(0)
        self.sig_tracks_changed.emit()
        self.sig_roi_changed.emit()
        self.sig_frame_range_changed.emit()
        self.sig_params_changed.emit()
        self.sig_display_changed.emit()
        self.sig_calibration_changed.emit()
        self.sig_dirty_changed.emit(False)
        self.sig_undo_state_changed.emit(False, False)
        self.sig_document_changed.emit()

    def open_video(self, path: str | Path) -> bool:
        path = Path(path)
        if not path.is_file():
            self.sig_error.emit("打开失败", f"视频文件不存在：{path}")
            return False
        try:
            self._cancel_all_tasks(wait_ms=2000)
            meta = self.frame_provider.open_source(path)
        except Exception as exc:
            logger.exception("打开视频失败: %s", path)
            self._emit_error("打开失败", exc)
            return False
        preset = self._default_preset()
        data = ProjectData(
            source_meta=meta,
            source_path=path,
            frame_range=None,
            analysis_roi=None,
            export_roi=None,
            params=preset.analysis.model_copy(deep=True),
            calibration=Calibration(),
            display=(preset.display.model_copy(deep=True) if preset.display is not None else DisplaySettings()),
            tracks=TrackSet(),
        )
        doc = Document(data, path=None)
        self.document = doc
        self.mode = DocumentMode.NORMAL.value
        self.source_missing = False
        self._recovery_path = None
        self._last_autosave_path = None
        self._non_undo_dirty = False
        self._last_dirty_emitted = None
        self.undo_stack.clear()
        self.current_frame = 0
        self.selection = frozenset()
        self.filter_ids = None
        self._analysis_task_id = None
        self._analysis_seq += 1
        self._update_timebase()
        self.preview_controller.set_source_path(path)
        self._update_metrics_inputs()
        self._update_recent("video", path)
        self._request_frame(0)
        self._auto_analyze_pending = bool(self.app_settings.auto_analyze_on_open)
        self._auto_tune_pending = bool(getattr(self.app_settings, "auto_tune_on_open", False))
        self._params_before_autotune = None
        self._last_autotune_result = None
        self.sig_document_changed.emit()
        self.sig_display_changed.emit()
        self.sig_params_changed.emit()
        self.sig_calibration_changed.emit()
        self.sig_roi_changed.emit()
        self.sig_frame_range_changed.emit()
        self.sig_tracks_changed.emit()
        self.sig_selection_changed.emit(self.selection)
        self.sig_filter_changed.emit(None)
        self.sig_frame_changed.emit(0)
        self.sig_undo_state_changed.emit(False, False)
        self._update_dirty()
        self._update_preview_state()
        self._maybe_auto_tune()
        self._maybe_auto_analyze()
        return True

    def _maybe_auto_tune(self) -> None:
        if not self._auto_tune_pending:
            return
        if self.document is None or self.is_read_only:
            self._auto_tune_pending = False
            return
        if not self.meta_ready:
            return
        if self.is_analyzing or self.is_autotuning:
            return
        self._auto_tune_pending = False
        self.request_autotune()

    def _update_metrics_inputs(self, *, schedule: bool = True, debounce_ms: int | None = None) -> None:
        self._schedule_metrics(schedule=schedule, debounce_ms=debounce_ms)

    def _maybe_auto_analyze(self) -> None:
        if not self._auto_analyze_pending:
            return
        if self.document is None or self.is_read_only:
            self._auto_analyze_pending = False
            return
        if self.document.data.source_meta.frame_count is None or self.document.data.source_meta.frame_count <= 0:
            return
        if self.is_autotuning or self._auto_tune_pending:
            return
        self._auto_analyze_pending = False
        self.start_analysis()

    def open_project(
        self,
        path: str | Path,
        *,
        recovery_path: str | Path | None = None,
        extra_search_dirs: list[str | Path] | None = None,
    ) -> bool:
        original_path = Path(path) if path is not None else None
        load_path = Path(recovery_path) if recovery_path is not None else Path(path)
        is_recovery = recovery_path is not None
        if not is_recovery:
            try:
                resolved_parent = load_path.resolve().parent
                if resolved_parent == Path(self._autosave_dir).resolve():
                    is_recovery = True
                    original_path = None
            except Exception:
                pass
        try:
            loaded = load_project(load_path, extra_search_dirs=extra_search_dirs)
        except Exception as exc:
            logger.exception("打开项目失败: %s", load_path)
            self._emit_error("打开项目失败", exc)
            return False

        data = loaded.data
        mode = DocumentMode.NORMAL.value
        source_missing = False
        status = loaded.source_status
        resolved_source: Path | None = loaded.source_path
        relocated = False
        tasks_cancelled = False

        def cancel_tasks_once() -> None:
            nonlocal tasks_cancelled
            if tasks_cancelled:
                return
            tasks_cancelled = True
            with contextlib.suppress(Exception):
                self._cancel_all_tasks(wait_ms=1500)

        if status in (SourceStatus.OK, SourceStatus.RELOCATED) and resolved_source is not None:
            cancel_tasks_once()
            try:
                actual_meta = self.frame_provider.open_source(resolved_source)
            except Exception as exc:
                logger.warning("打开项目源视频失败: %s", exc)
                actual_meta = None
            if actual_meta is None:
                mode = _READ_ONLY_MODE
                source_missing = True
                resolved_source = None
            else:
                if actual_meta.width != data.source_meta.width or actual_meta.height != data.source_meta.height:
                    self.sig_toast.emit(
                        "warning",
                        f"源视频尺寸 {actual_meta.width}×{actual_meta.height} 与项目记录 "
                        f"{data.source_meta.width}×{data.source_meta.height} 不一致，已进入只读模式",
                    )
                    with contextlib.suppress(Exception):
                        self.frame_provider.clear()
                    mode = _READ_ONLY_MODE
                    source_missing = True
                    resolved_source = None
                else:
                    if status == SourceStatus.RELOCATED:
                        relocated = True
                        self.sig_toast.emit("info", f"源视频已重新定位: {resolved_source}")
                    if actual_meta.frame_count is not None:
                        data.source_meta = VideoMeta(
                            width=data.source_meta.width,
                            height=data.source_meta.height,
                            fps=data.source_meta.fps,
                            frame_count=actual_meta.frame_count,
                            rotation=data.source_meta.rotation,
                            duration_s=data.source_meta.duration_s,
                            codec=actual_meta.codec or data.source_meta.codec,
                            pixel_format=actual_meta.pixel_format or data.source_meta.pixel_format,
                            is_vfr=actual_meta.is_vfr,
                            bit_depth=actual_meta.bit_depth or data.source_meta.bit_depth,
                        )
        else:
            # MISSING or MISMATCH
            action = "readonly"
            chosen_path: Path | None = None
            if self.source_locate_handler is not None:
                try:
                    result = self.source_locate_handler(loaded)
                except Exception:
                    logger.exception("源视频定位对话框失败")
                    result = None
                if result is not None:
                    if isinstance(result, dict):
                        action = str(result.get("action", "cancel"))
                        chosen_path = result.get("path")
                    else:
                        action = str(result[0])
                        chosen_path = result[1] if len(result) > 1 else None
                else:
                    action = "cancel"
            if action == "cancel":
                return False
            if action == "relocate" and chosen_path is not None:
                candidate = Path(chosen_path)
                if not candidate.is_file():
                    self.sig_error.emit("重新定位失败", f"文件不存在：{candidate}")
                    return False
                cancel_tasks_once()
                try:
                    actual_meta = self.frame_provider.open_source(candidate)
                except Exception as exc:
                    self._emit_error("重新定位失败", exc)
                    return False
                if actual_meta.width != data.source_meta.width or actual_meta.height != data.source_meta.height:
                    self.sig_error.emit(
                        "重新定位失败",
                        "所选视频尺寸与项目记录不一致，无法绑定",
                    )
                    with contextlib.suppress(Exception):
                        self.frame_provider.clear()
                    return False
                manifest_source = getattr(getattr(loaded, "manifest", None), "source", None)
                expected_fp = getattr(manifest_source, "fingerprint", None)
                expected_size = getattr(manifest_source, "size_bytes", None)
                if expected_fp and not expected_fp.endswith("0" * 64):
                    try:
                        from qtracker.core.project.model import source_fingerprint

                        if expected_size and candidate.stat().st_size != expected_size:
                            raise ValueError("文件大小与项目记录不一致")
                        if source_fingerprint(candidate) != expected_fp:
                            raise ValueError("文件内容指纹与项目记录不一致")
                    except Exception as exc:
                        self.sig_error.emit("重新定位失败", f"所选视频与项目不匹配：{exc}")
                        with contextlib.suppress(Exception):
                            self.frame_provider.clear()
                        return False
                data.source_path = candidate
                resolved_source = candidate
                relocated = True
                if actual_meta.frame_count is not None:
                    data.source_meta = VideoMeta(
                        width=data.source_meta.width,
                        height=data.source_meta.height,
                        fps=data.source_meta.fps,
                        frame_count=actual_meta.frame_count,
                        rotation=data.source_meta.rotation,
                        duration_s=data.source_meta.duration_s,
                        codec=actual_meta.codec or data.source_meta.codec,
                        pixel_format=actual_meta.pixel_format or data.source_meta.pixel_format,
                        is_vfr=actual_meta.is_vfr,
                        bit_depth=actual_meta.bit_depth or data.source_meta.bit_depth,
                    )
                status = SourceStatus.RELOCATED
            else:
                # Open data read-only without a video background
                cancel_tasks_once()
                try:
                    if hasattr(self.frame_provider, "clear"):
                        self.frame_provider.clear()
                except Exception:
                    pass
                mode = _READ_ONLY_MODE
                source_missing = True
                resolved_source = None
        if mode == DocumentMode.NORMAL.value and resolved_source is None:
            mode = _READ_ONLY_MODE
            source_missing = True
        elif mode == DocumentMode.READ_ONLY.value:
            try:
                if hasattr(self.frame_provider, "clear"):
                    self.frame_provider.clear()
            except Exception:
                pass

        # Commit the new document
        cancel_tasks_once()
        self.preview_controller.cancel()
        self.metrics_controller.clear()
        self._auto_analyze_pending = False
        self._auto_tune_pending = False
        self._params_before_autotune = None
        self._last_autotune_result = None
        doc = Document(data, path=(original_path if is_recovery else loaded.project_path))
        self.document = doc
        self.mode = mode
        self.source_missing = source_missing
        self._recovery_path = Path(load_path) if is_recovery else None
        self.document.recovery_project_path = original_path if is_recovery else None
        self._last_autosave_path = self._recovery_path
        self.undo_stack.clear()
        self._non_undo_dirty = bool(is_recovery or relocated)
        if is_recovery:
            doc.path = original_path
            doc.dirty = True
        else:
            doc.dirty = False
        self._last_dirty_emitted = None
        frame_count = doc.data.source_meta.frame_count or 0
        ui = loaded.ui_state or {}
        saved_frame = ui.get("current_frame", 0)
        try:
            saved_frame = int(saved_frame)
        except Exception:
            saved_frame = 0
        if frame_count > 0:
            self.current_frame = max(0, min(saved_frame, frame_count - 1))
        else:
            self.current_frame = max(0, saved_frame)
        valid_ids = set(doc.data.tracks.ids())
        saved_selection = ui.get("selection", []) or []
        self.selection = frozenset(int(tid) for tid in saved_selection if int(tid) in valid_ids)
        self.filter_ids = None
        self._update_timebase()
        self.preview_controller.set_source_path(doc.data.source_path if not self.is_read_only else None)
        self._update_metrics_inputs()
        if not is_recovery:
            self._update_recent("project", loaded.project_path)
        for warning in loaded.warnings:
            self.sig_toast.emit("warning", warning)
        if not self.is_read_only and frame_count > 0:
            self._request_frame(self.current_frame)
        self.sig_document_changed.emit()
        self.sig_display_changed.emit()
        self.sig_params_changed.emit()
        self.sig_calibration_changed.emit()
        self.sig_roi_changed.emit()
        self.sig_frame_range_changed.emit()
        self.sig_tracks_changed.emit()
        self.sig_selection_changed.emit(self.selection)
        self.sig_filter_changed.emit(None)
        self.sig_frame_changed.emit(self.current_frame)
        self.sig_undo_state_changed.emit(False, False)
        self._update_dirty()
        self._update_preview_state()
        return True

    # ----- save / maybe_save / autosave ---------------------------------
    def _thumbnail_png(self) -> bytes | None:
        if self._thumbnail_provider is None:
            return None
        try:
            value = self._thumbnail_provider()
            if isinstance(value, (bytes, bytearray)):
                return bytes(value)
            return None
        except Exception:
            logger.debug("生成项目缩略图失败", exc_info=True)
            return None

    def _ui_state(self) -> dict:
        return {"current_frame": int(self.current_frame), "selection": sorted(int(i) for i in self.selection)}

    def _save_to_path(self, path: Path) -> bool:
        doc = self.document
        if doc is None:
            return False
        path = Path(path)
        self.sig_busy_changed.emit(True)
        try:
            save_project(
                path,
                doc.data,
                app_version=__version__,
                thumbnail_png=self._thumbnail_png(),
                ui_state=self._ui_state(),
            )
        except Exception as exc:
            logger.exception("保存项目失败: %s", path)
            self._emit_error("保存失败", exc)
            return False
        finally:
            self.sig_busy_changed.emit(False)
        old_doc_path = doc.path
        doc.mark_saved(path)
        self.undo_stack.setClean()
        self._non_undo_dirty = False
        doc.dirty = False
        # Remove recovery/autosave files for the saved document.
        remove_autosave(autosave_path(self._autosave_dir, path))
        if old_doc_path is not None and old_doc_path != path:
            remove_autosave(autosave_path(self._autosave_dir, old_doc_path))
        if self._recovery_path is not None:
            remove_autosave(self._recovery_path)
            self._recovery_path = None
        self._params_before_autotune = None
        self._last_autotune_result = None
        if old_doc_path is None:
            remove_autosave(autosave_path(self._autosave_dir, None, session_id=self._session_id))
        self._last_autosave_path = None
        self._update_recent("project", path)
        self._update_dirty()
        if self._last_dirty_emitted is not False:
            self._last_dirty_emitted = False
            self.sig_dirty_changed.emit(False)
        self.sig_toast.emit("success", f"已保存：{path}")
        return True

    def save(self) -> bool:
        doc = self.document
        if doc is None:
            return False
        if doc.path is None:
            return self.save_as(None)
        return self._save_to_path(doc.path)

    def save_as(self, path: str | Path | None = None) -> bool:
        doc = self.document
        if doc is None:
            return False
        if path is None:
            start_dir = str(doc.path.parent) if doc.path is not None else str(Path.cwd())
            suggested = str(Path(start_dir) / ((doc.path.stem if doc.path else "project") + ".qtrk"))
            chosen, _ = QFileDialog.getSaveFileName(
                self.dialog_parent,
                self.tr("项目另存为"),
                suggested,
                self.tr("QTracker 项目 (*.qtrk)"),
            )
            if not chosen:
                return False
            path = chosen
        return self._save_to_path(Path(path))

    def _ask_save_changes(self) -> str:
        box = QMessageBox(self.dialog_parent)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(self.tr("未保存的更改"))
        box.setText(self.tr("文档有未保存的更改，是否保存？"))
        box.setStandardButtons(
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel
        )
        box.setDefaultButton(QMessageBox.StandardButton.Save)
        box.setButtonText(QMessageBox.StandardButton.Save, self.tr("保存"))
        box.setButtonText(QMessageBox.StandardButton.Discard, self.tr("不保存"))
        box.setButtonText(QMessageBox.StandardButton.Cancel, self.tr("取消"))
        ret = box.exec()
        if ret == QMessageBox.StandardButton.Save:
            return "save"
        if ret == QMessageBox.StandardButton.Discard:
            return "discard"
        return "cancel"

    def maybe_save(self) -> bool:
        doc = self.document
        if doc is None or not self.dirty:
            return True
        choice = self._ask_save_changes()
        if choice == "cancel":
            return False
        if choice == "save":
            ok = self.save()
            return bool(ok)
        if choice == "discard":
            self._remove_document_autosaves(doc)
            self._non_undo_dirty = False
            doc.dirty = False
            self._update_dirty()
            return True
        return False

    def trigger_autosave(self) -> None:
        self._autosave_tick()

    def _autosave_tick(self) -> None:
        doc = self.document
        if doc is None or not self.dirty or self.is_read_only:
            return
        if self._autosave_task_id is not None:
            snapshot = self.task_manager.get(self._autosave_task_id)
            if snapshot is not None and snapshot.state in (TaskState.QUEUED, TaskState.RUNNING, TaskState.CANCELLING):
                return
            self._autosave_task_id = None
        try:
            data_snapshot = doc.snapshot_for_save()
            project_path = doc.path
            ui_state = self._ui_state()
            session_id = self._session_id
            autosave_dir = self._autosave_dir
            doc_ref = doc
            task_id = self.task_manager.submit(
                "autosave",
                self.tr("自动保存"),
                lambda ctx, d=data_snapshot, pp=project_path, ui=ui_state, sid=session_id, ad=autosave_dir: (
                    write_autosave(
                        ad,
                        d,
                        app_version=__version__,
                        project_path=pp,
                        session_id=sid,
                        ui_state=ui,
                    )
                ),
                exclusive_key="autosave",
                on_success=lambda result, ref=doc_ref: self._on_autosave_success(result, ref),
                on_finish=lambda snapshot: self._on_autosave_finish(snapshot),
            )
        except Exception as exc:
            self._persist_failure(exc)
            if not self._autosave_failure_notified:
                self._autosave_failure_notified = True
                self.sig_toast.emit("error", f"自动保存失败：{exc}")
            return
        self._autosave_task_id = task_id

    def _on_autosave_success(self, result: Path, doc_ref: Document) -> None:
        if self.document is doc_ref and self.dirty:
            self._last_autosave_path = Path(result)
        elif self.document is not None:
            # Document was saved, discarded or replaced while autosave was in flight.
            # When closed back to the welcome page (document is None), keep the
            # recovery file so it remains recoverable.
            remove_autosave(result)

    def _on_autosave_finish(self, snapshot: TaskSnapshot) -> None:
        if snapshot.id == self._autosave_task_id:
            self._autosave_task_id = None
        if snapshot.state == TaskState.FAILED:
            logger.warning("自动保存任务失败: %s", snapshot.error)
            if not self._autosave_failure_notified:
                self._autosave_failure_notified = True
                self.sig_toast.emit("error", "自动保存失败，详情请查看日志")

    # ----- frame / selection / settings -----
    def _request_frame(self, frame: int) -> None:
        doc = self.document
        if doc is None or self.is_read_only:
            return
        if doc.data.source_path is None:
            return
        count = doc.data.source_meta.frame_count
        if count is not None and count > 0 and not (0 <= frame < count):
            return
        if count == 0:
            return
        try:
            self.frame_provider.request_frame(int(frame))
        except Exception:
            logger.debug("请求帧失败: %s", frame, exc_info=True)

    def _on_provider_frame_ready(self, index: int, generation: int, rgb) -> None:
        if generation != getattr(self.frame_provider, "generation", generation):
            return
        doc = self.document
        if doc is None or self.is_read_only:
            return
        if index != self.current_frame:
            return
        self.sig_frame_ready.emit(int(index), int(generation), rgb)

    def _on_provider_frame_failed(self, index: int, generation: int, message: str) -> None:
        if generation != getattr(self.frame_provider, "generation", generation):
            return
        if index != self.current_frame:
            return
        self.sig_frame_failed.emit(int(index), int(generation), str(message))

    def _on_provider_meta_updated(self, meta: VideoMeta, index) -> None:
        doc = self.document
        if doc is None:
            return
        provider_path = getattr(self.frame_provider, "source_path", None)
        if (
            provider_path is not None
            and doc.data.source_path is not None
            and Path(provider_path).resolve() != Path(doc.data.source_path).resolve()
        ):
            return
        if doc.data.source_meta.frame_count != meta.frame_count or doc.data.source_meta.is_vfr != meta.is_vfr:
            doc.data.source_meta = VideoMeta(
                width=doc.data.source_meta.width,
                height=doc.data.source_meta.height,
                fps=doc.data.source_meta.fps,
                frame_count=meta.frame_count,
                rotation=doc.data.source_meta.rotation,
                duration_s=doc.data.source_meta.duration_s,
                codec=meta.codec or doc.data.source_meta.codec,
                pixel_format=meta.pixel_format or doc.data.source_meta.pixel_format,
                is_vfr=meta.is_vfr,
                bit_depth=meta.bit_depth or doc.data.source_meta.bit_depth,
            )
            doc.touch()
        if self.is_read_only:
            return
        self._update_timebase(index)
        self._schedule_metrics()
        self.preview_controller.set_source_path(doc.data.source_path)
        self.sig_meta_changed.emit()
        if meta.frame_count is not None and meta.frame_count > 0:
            if self.current_frame >= meta.frame_count:
                self.current_frame = meta.frame_count - 1
                self.sig_frame_changed.emit(self.current_frame)
            if self.document is not None and self.current_frame == 0:
                self._request_frame(0)
            self._maybe_auto_tune()
            self._maybe_auto_analyze()

    def set_frame(self, frame: int) -> None:
        doc = self.document
        if doc is None:
            return
        try:
            target = int(frame)
        except (TypeError, ValueError) as exc:
            self._emit_error("帧切换失败", exc)
            return
        count = self.frame_count
        target = max(0, min(target, count - 1)) if count > 0 else max(0, target)
        if target == self.current_frame:
            return
        self.current_frame = target
        self.preview_controller.cancel()
        self.sig_frame_changed.emit(self.current_frame)
        if not self.is_read_only:
            self._request_frame(self.current_frame)
        self._update_preview_state()

    def set_current_frame_from_playback(self, frame: int) -> None:
        doc = self.document
        if doc is None:
            return
        try:
            target = int(frame)
        except (TypeError, ValueError):
            return
        count = self.frame_count
        target = max(0, min(target, count - 1)) if count > 0 else max(0, target)
        if target == self.current_frame:
            return
        self.current_frame = target
        self.preview_controller.cancel()
        self.sig_frame_changed.emit(self.current_frame)
        if not self.is_read_only:
            self._request_frame(self.current_frame)

    def set_selection(self, ids: Iterable[int]) -> None:
        doc = self.document
        try:
            raw = frozenset(int(i) for i in (ids or ()))
        except (TypeError, ValueError) as exc:
            self._emit_error("选择失败", exc)
            return
        if doc is not None:
            valid_ids = set(doc.data.tracks.ids())
            new_selection = frozenset(tid for tid in raw if tid in valid_ids)
        else:
            new_selection = frozenset()
        if new_selection == self.selection:
            return
        self.selection = new_selection
        self.sig_selection_changed.emit(self.selection)

    def set_filter_ids(self, ids: Iterable[int] | None) -> None:
        if ids is None:
            new_filter = None
        else:
            try:
                values = frozenset(int(i) for i in ids)
            except (TypeError, ValueError) as exc:
                self._emit_error("筛选失败", exc)
                return
            new_filter = values or None
        if new_filter == self.filter_ids:
            return
        self.filter_ids = new_filter
        self.sig_filter_changed.emit(self.filter_ids)

    def set_display(self, display: DisplaySettings) -> None:
        doc = self.document
        if doc is None:
            return
        if not isinstance(display, DisplaySettings):
            self.sig_error.emit("显示设置无效", "需要 DisplaySettings")
            return
        if display == doc.data.display:
            return
        doc.data.display = display
        self._mark_non_undo_dirty()
        self.sig_display_changed.emit()

    def set_calibration(self, calibration: Calibration) -> None:
        doc = self.document
        if doc is None:
            return
        if not isinstance(calibration, Calibration):
            self.sig_error.emit("校准无效", "需要 Calibration")
            return
        if calibration == doc.data.calibration:
            return
        doc.data.calibration = calibration
        doc.data.display = doc.data.display.model_copy(
            update={"speed_units": "um" if calibration.px_per_um is not None else "px"}
        )
        self._mark_non_undo_dirty()
        self._update_timebase()
        self.sig_calibration_changed.emit()
        self.sig_display_changed.emit()
        self._schedule_metrics()
        if not self.is_analyzing:
            self._update_preview_state()

    def set_params(self, params: AnalysisParams) -> None:
        doc = self.document
        if doc is None:
            return
        if not isinstance(params, AnalysisParams):
            self.sig_error.emit("参数无效", "需要 AnalysisParams")
            return
        try:
            normalized = params.model_copy(update={"roi": doc.data.analysis_roi, "frame_range": doc.data.frame_range})
            if doc.data.source_meta.frame_count is not None:
                normalized.validate_for_meta(doc.data.source_meta)
        except Exception as exc:
            self._emit_error("参数无效", exc)
            return
        if normalized == doc.data.params:
            return
        doc.data.params = normalized
        if not self._applying_autotune:
            self._params_before_autotune = None
        self._mark_non_undo_dirty()
        self.sig_params_changed.emit()
        if not self.is_analyzing:
            self._update_preview_state()

    def set_frame_range(self, frame_range: FrameRange | None) -> None:
        doc = self.document
        if doc is None:
            return
        if frame_range is not None:
            if not isinstance(frame_range, FrameRange):
                self.sig_error.emit("帧范围无效", "需要 FrameRange 或 None")
                return
            count = doc.data.source_meta.frame_count
            if count is not None and frame_range.end > count:
                self.sig_error.emit("帧范围无效", f"帧范围超出视频总帧数 {count}")
                return
        if frame_range == doc.data.frame_range:
            return
        doc.data.frame_range = frame_range
        self._mark_non_undo_dirty()
        self.sig_frame_range_changed.emit()
        self.sig_params_changed.emit()
        if not self.is_analyzing:
            self._update_preview_state()

    def set_roi(self, kind: str, roi: ROI | None) -> None:
        doc = self.document
        if doc is None:
            return
        if roi is not None:
            if not isinstance(roi, ROI):
                self.sig_error.emit("ROI 无效", "需要 ROI 或 None")
                return
            meta = doc.data.source_meta
            if roi.x1 > meta.width or roi.y1 > meta.height:
                self.sig_error.emit("ROI 无效", f"ROI 超出视频画面 {meta.width}x{meta.height}")
                return
        if kind == "analysis":
            if doc.data.analysis_roi == roi:
                return
            doc.data.analysis_roi = roi
        else:
            if doc.data.export_roi == roi:
                return
            doc.data.export_roi = roi
        self._mark_non_undo_dirty()
        self.sig_roi_changed.emit()
        if kind == "analysis" and not self.is_analyzing:
            self._update_preview_state()

    def set_analysis_roi(self, roi: ROI | None) -> None:
        self.set_roi("analysis", roi)

    def set_export_roi(self, roi: ROI | None) -> None:
        self.set_roi("export", roi)

    # ----- editing commands ---------------------------------------------
    def _editable_track_set(self, *, allow_analyzing: bool = False) -> TrackSet | None:
        doc = self.document
        if doc is None:
            return None
        if self.is_read_only:
            self.sig_error.emit("只读模式", "当前项目处于只读模式，无法编辑轨迹")
            return None
        if self.is_analyzing and not allow_analyzing:
            self.sig_error.emit("分析进行中", "分析进行中，暂时无法编辑轨迹")
            return None
        return doc.data.tracks

    def _push_command(self, command, title: str = "编辑失败") -> bool:
        try:
            self.undo_stack.push(command)
            return True
        except Exception as exc:
            logger.warning("执行编辑命令失败: %s", exc)
            self._emit_error(title, exc)
            return False

    def next_particle_id(self) -> int:
        doc = self.document
        if doc is None:
            return 1
        ids = doc.data.tracks.ids()
        return (max(ids) if ids else 0) + 1

    def add_observation(self, frame: int, x: float, y: float, track_id: int | None = None) -> int | None:
        ts = self._editable_track_set()
        if ts is None:
            return None
        if isinstance(frame, bool) or not isinstance(frame, int) or frame < 0:
            self.sig_error.emit("添加粒子失败", f"帧号必须为 >=0 的整数: {frame!r}")
            return None
        try:
            x = float(x)
            y = float(y)
            target_id = self.next_particle_id() if track_id is None else int(track_id)
        except (TypeError, ValueError) as exc:
            self._emit_error("添加粒子失败", exc)
            return None
        if target_id < 1:
            self.sig_error.emit("添加粒子失败", f"粒子 ID 必须 >=1: {target_id}")
            return None
        if x != x or y != y or abs(x) == float("inf") or abs(y) == float("inf"):
            self.sig_error.emit("添加粒子失败", "坐标必须为有限数值")
            return None
        command = SetObservationCommand(ts, target_id, frame, x, y, text=self.tr("添加粒子"))
        if not self._push_command(command, "添加粒子失败"):
            return None
        return command.resolved_track_id

    def move_selected(self, frame: int, delta_by_id: dict[int, tuple[float, float]]) -> None:
        ts = self._editable_track_set()
        if ts is None:
            return
        if not isinstance(delta_by_id, dict) or not delta_by_id:
            return
        doc = self.document
        meta = doc.data.source_meta if doc is not None else None
        commands: list[SetObservationCommand] = []
        for raw_id, delta in delta_by_id.items():
            tid = int(raw_id)
            track = ts.get(tid)
            if track is None:
                self.sig_error.emit("移动失败", f"轨迹不存在: {tid}")
                return
            pos = track.get(int(frame))
            if pos is None:
                self.sig_error.emit("移动失败", f"轨迹 {tid} 在帧 {frame} 没有观测")
                return
            try:
                dx, dy = float(delta[0]), float(delta[1])
            except Exception as exc:
                self._emit_error("移动失败", exc)
                return
            if dx != dx or dy != dy or abs(dx) == float("inf") or abs(dy) == float("inf"):
                self.sig_error.emit("移动失败", "位移必须为有限数值")
                return
            if dx == 0.0 and dy == 0.0:
                continue
            new_x, new_y = pos[0] + dx, pos[1] + dy
            if meta is not None:
                new_x = min(max(0.0, new_x), float(max(0, meta.width - 1)))
                new_y = min(max(0.0, new_y), float(max(0, meta.height - 1)))
            commands.append(SetObservationCommand(ts, tid, frame, new_x, new_y, text=self.tr("移动粒子")))
        if not commands:
            return
        self.undo_stack.beginMacro(self.tr("移动粒子"))
        try:
            for cmd in commands:
                try:
                    self.undo_stack.push(cmd)
                except Exception as exc:
                    logger.warning("移动命令失败: %s", exc)
                    self._emit_error("移动失败", exc)
                    break
        finally:
            self.undo_stack.endMacro()

    def delete_selected_observations(self, frame: int) -> None:
        ts = self._editable_track_set()
        if ts is None or not self.selection:
            return
        if isinstance(frame, bool) or not isinstance(frame, int) or frame < 0:
            self.sig_error.emit("删除观测失败", f"帧号无效: {frame!r}")
            return
        ids = [
            tid for tid in self.selection if ts.get(tid) is not None and ts.get(tid).index_of(int(frame)) is not None
        ]
        if not ids:
            return
        command = DeleteObservationsCommand(ts, frame, ids)
        self._push_command(command, "删除观测失败")

    def delete_selected_tracks(self) -> None:
        ts = self._editable_track_set()
        if ts is None or not self.selection:
            return
        command = DeleteTrackCommand(ts, sorted(self.selection))
        self._push_command(command, "删除轨迹失败")

    def merge_selected(self) -> int | None:
        ts = self._editable_track_set()
        if ts is None:
            return None
        ids = sorted(self.selection)
        if len(ids) < 2 or any(ts.get(tid) is None for tid in ids):
            self.sig_error.emit("合并粒子失败", "合并至少需要选择 2 条不同轨迹")
            return None
        command = MergeTracksCommand(ts, ids)
        if not self._push_command(command, "合并粒子失败"):
            return None
        kept = command.kept_id
        if kept is not None and self.selection != frozenset({kept}):
            self.set_selection([kept])
        return kept

    def merge_tracks(self, track_ids: Iterable[int]) -> int | None:
        ts = self._editable_track_set()
        if ts is None:
            return None
        ids = sorted({int(tid) for tid in track_ids})
        if len(ids) < 2 or any(ts.get(tid) is None for tid in ids):
            self.sig_error.emit("合并粒子失败", "合并至少需要 2 条不同轨迹")
            return None
        command = MergeTracksCommand(ts, ids)
        if not self._push_command(command, "合并粒子失败"):
            return None
        kept = command.kept_id
        if kept is not None:
            self.set_selection([kept])
        return kept

    def split_track(self, track_id: int, frame: int) -> int | None:
        ts = self._editable_track_set()
        if ts is None:
            return None
        tid = int(track_id)
        track = ts.get(tid)
        if track is None:
            self.sig_error.emit("拆分轨迹失败", f"轨迹不存在: {tid}")
            return None
        if isinstance(frame, bool) or not isinstance(frame, int) or frame < 0:
            self.sig_error.emit("拆分轨迹失败", f"拆分帧号无效: {frame!r}")
            return None
        if not bool((track.frames < frame).any() and (track.frames >= frame).any()):
            self.sig_error.emit("拆分轨迹失败", "拆分帧两侧都必须存在观测")
            return None
        command = SplitTrackCommand(ts, tid, frame)
        if not self._push_command(command, "拆分轨迹失败"):
            return None
        return command.new_track_id

    def relabel_track(self, old_id: int, new_id: int) -> None:
        ts = self._editable_track_set()
        if ts is None:
            return
        old_id = int(old_id)
        new_id = int(new_id)
        if new_id < 1:
            self.sig_error.emit("重命名粒子失败", f"新粒子 ID 必须 >=1: {new_id}")
            return
        if new_id == old_id:
            return
        if ts.get(old_id) is None:
            self.sig_error.emit("重命名粒子失败", f"轨迹不存在: {old_id}")
            return
        if ts.get(new_id) is not None:
            self.sig_error.emit("重命名粒子失败", f"目标粒子 ID 已存在: {new_id}")
            return
        was_selected = old_id in self.selection
        command = RelabelTrackCommand(ts, old_id, new_id)
        if not self._push_command(command, "重命名粒子失败"):
            return
        if was_selected:
            self.set_selection([new_id])

    def interpolate_gap(self, track_id: int, frame_from: int, frame_to: int) -> None:
        ts = self._editable_track_set()
        if ts is None:
            return
        tid = int(track_id)
        track = ts.get(tid)
        if track is None:
            self.sig_error.emit("补齐缺口失败", f"轨迹不存在: {tid}")
            return
        if frame_from >= frame_to:
            self.sig_error.emit("补齐缺口失败", "需满足起始帧 < 结束帧")
            return
        if track.index_of(int(frame_from)) is None or track.index_of(int(frame_to)) is None:
            self.sig_error.emit("补齐缺口失败", "插值区间两端必须都有观测")
            return
        if not any(track.index_of(int(frame)) is None for frame in range(int(frame_from) + 1, int(frame_to))):
            self.sig_error.emit("补齐缺口失败", "区间内没有缺失帧")
            return
        command = InterpolateGapCommand(ts, tid, frame_from, frame_to)
        self._push_command(command, "补齐缺口失败")

    def undo(self) -> None:
        doc = self.document
        if doc is None or self.is_read_only:
            return
        if self.is_analyzing:
            self.sig_error.emit("分析进行中", "分析进行中，暂时无法撤销")
            return
        self.undo_stack.undo()

    def redo(self) -> None:
        doc = self.document
        if doc is None or self.is_read_only:
            return
        if self.is_analyzing:
            self.sig_error.emit("分析进行中", "分析进行中，暂时无法重做")
            return
        self.undo_stack.redo()

    # ----- analysis ------------------------------------------------------
    def _confirm_reanalysis_dialog(self) -> bool:
        if self.confirm_reanalysis is not None:
            try:
                return bool(self.confirm_reanalysis())
            except Exception:
                return False
        doc = self.document
        tracks = doc.data.tracks if doc is not None else TrackSet()
        manual_count = sum(1 for track in tracks if any(int(s) == 1 for s in track.sources.tolist()))
        text = self.tr(
            "将用新的分析结果替换当前 {count} 条轨迹（其中 {manual} 条含手工修正）。"
            "旧结果会保留在撤销历史中，可用 Ctrl+Z 撤销。"
        ).format(count=len(tracks), manual=manual_count)
        ret = QMessageBox.question(
            self.dialog_parent,
            self.tr("重新分析"),
            text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return ret == QMessageBox.StandardButton.Yes

    def start_analysis(self, params: AnalysisParams | None = None) -> bool:
        doc = self.document
        if doc is None:
            return False
        if self.is_read_only:
            self.sig_error.emit("只读模式", "当前文档没有可用源视频，无法分析")
            return False
        if self.is_analyzing:
            self.sig_error.emit("分析进行中", "已有分析任务正在进行")
            return False
        if doc.data.source_path is None:
            self.sig_error.emit("无法分析", "没有可用的源视频路径")
            return False
        if not self.meta_ready:
            self.sig_error.emit("无法分析", "正在读取视频信息，请稍候")
            return False
        if len(doc.data.tracks) > 0 and not self._confirm_reanalysis_dialog():
            return False
        try:
            effective = (
                params.model_copy(deep=True)
                if params is not None
                else doc.effective_analysis_params().model_copy(deep=True)
            )
            if params is None:
                effective = doc.effective_analysis_params().model_copy(deep=True)
            else:
                effective = params.model_copy(
                    update={
                        "roi": doc.data.analysis_roi,
                        "frame_range": doc.data.frame_range,
                    }
                )
            effective.validate_for_meta(doc.data.source_meta)
        except Exception as exc:
            self._emit_error("分析参数无效", exc)
            return False
        self.preview_controller.cancel()
        self._analysis_seq += 1
        seq = self._analysis_seq
        doc_ref = doc
        old_tracks = doc.data.tracks.copy()
        source_path = doc.data.source_path
        execution = getattr(self.app_settings, "analysis_execution", "auto")
        self._auto_analyze_pending = False
        self._analysis_doc_ref = doc_ref
        try:
            task_id = self.task_manager.submit(
                "analysis",
                self.tr("粒子分析"),
                lambda ctx, p=effective, sp=source_path, ex=execution: run_analysis(
                    ctx,
                    source_path=sp,
                    params=p,
                    **({} if ex == "auto" else {"execution": ex}),
                ),
                exclusive_key="analysis",
                on_success=lambda result, s=seq, ref=doc_ref, old=old_tracks: self._on_analysis_success(
                    result, s, ref, old
                ),
                on_finish=lambda snapshot, s=seq: self._on_analysis_finished(snapshot, s),
            )
        except Exception as exc:
            logger.exception("提交分析任务失败")
            self._emit_error("无法开始分析", exc)
            return False
        self._analysis_task_id = task_id
        self.sig_analysis_state_changed.emit(True)
        return True

    def _on_analysis_success(self, result, seq: int, doc_ref: Document, old_tracks: TrackSet) -> None:
        if self.document is not doc_ref or seq != self._analysis_seq:
            logger.info("丢弃过期的分析结果: seq=%s", seq)
            return
        if not isinstance(result, TrackSet):
            self.sig_error.emit("分析失败", "分析任务返回了无效结果")
            return
        try:
            command = ReplaceTracksCommand(
                doc_ref.data.tracks,
                result,
                old_tracks=old_tracks,
                text=self.tr("重新分析"),
            )
            self.undo_stack.push(command)
        except Exception as exc:
            logger.exception("应用分析结果失败")
            self._emit_error("分析失败", exc)
            return
        # Selection is filtered by _on_undo_index_changed; make sure.
        valid_ids = set(doc_ref.data.tracks.ids())
        new_selection = frozenset(tid for tid in self.selection if tid in valid_ids)
        if new_selection != self.selection:
            self.set_selection(new_selection)
        self._update_dirty()
        message = self.tr("分析完成：{tracks} 条轨迹，{obs} 个观测").format(
            tracks=len(doc_ref.data.tracks),
            obs=doc_ref.data.tracks.all_observation_count(),
        )
        self.sig_toast.emit("success", message)
        self.sig_analysis_finished.emit(True, message)
        self._schedule_metrics()

    def _on_analysis_finished(self, snapshot: TaskSnapshot, seq: int) -> None:
        if snapshot.id != self._analysis_task_id:
            return
        self._analysis_task_id = None
        self._analysis_doc_ref = None
        self.sig_analysis_state_changed.emit(False)
        if snapshot.state == TaskState.CANCELLED:
            self.sig_toast.emit("info", self.tr("分析已取消"))
            self.sig_analysis_finished.emit(False, self.tr("分析已取消"))
        elif snapshot.state == TaskState.FAILED:
            message = snapshot.error or self.tr("未知错误")
            self.sig_error.emit("分析失败", message)
            self.sig_analysis_finished.emit(False, message)
        self._update_preview_state()

    def cancel_analysis(self) -> None:
        if self._analysis_task_id is None:
            return
        self.task_manager.cancel(self._analysis_task_id)

    # ----- intelligent auto-tuning --------------------------------------
    def request_autotune(
        self,
        *,
        samples: Iterable[SampleBox] | None = None,
        frame_indices: Iterable[int] | None = None,
    ) -> bool:
        doc = self.document
        if doc is None:
            return False
        if self.is_read_only:
            self.sig_error.emit(self.tr("无法自动调参"), self.tr("当前处于只读模式，没有可用的源视频"))
            return False
        if self.is_analyzing:
            self.sig_error.emit(self.tr("无法自动调参"), self.tr("分析任务正在进行中"))
            return False
        if doc.data.source_path is None or not self.meta_ready:
            self.sig_error.emit(self.tr("无法自动调参"), self.tr("视频帧信息尚未就绪"))
            return False
        sample_list = list(samples) if samples else None
        indices: list[int] | None
        frame_range = doc.data.frame_range
        range_start = frame_range.start if frame_range is not None else 0
        range_end = frame_range.end if frame_range is not None else int(doc.data.source_meta.frame_count or 1)
        range_end = max(range_start + 1, range_end)
        if frame_indices is not None:
            indices = [
                max(range_start, min(int(i), range_end - 1)) for i in frame_indices if range_start <= int(i) < range_end
            ] or [range_start]
        elif sample_list:
            # Sample boxes belong to the frame they were drawn on.
            indices = [int(self.current_frame)]
        else:
            anchor = max(range_start, min(int(self.current_frame), range_end - 1))
            offsets = sample_autotune_indices(anchor - range_start, range_end - range_start, max_frames=3)
            indices = [range_start + offset for offset in offsets]
        # Preserve original params before the first tuning session
        if self._params_before_autotune is None and not self.is_autotuning:
            self._params_before_autotune = doc.data.params.model_copy(deep=True)
        # Keep the current preview visible while tuning; the preview is refreshed
        # once the result is applied (including when parameters are unchanged).
        self._autotune_seq += 1
        seq = self._autotune_seq
        doc_ref = doc
        base_params = doc.data.params.model_copy(
            deep=True,
            update={"roi": doc.data.analysis_roi, "frame_range": doc.data.frame_range},
        )
        source_path = doc.data.source_path
        roi = doc.data.analysis_roi
        try:
            task_id = self.task_manager.submit(
                "autotune",
                self.tr("智能推荐参数"),
                lambda ctx, sp=source_path, bp=base_params, r=roi, sm=sample_list, idx=indices: run_autotune(
                    ctx,
                    source_path=sp,
                    base_params=bp,
                    roi=r,
                    samples=sm,
                    frame_indices=idx,
                ),
                exclusive_key="autotune",
                replace_existing=True,
                on_success=lambda result, s=seq, ref=doc_ref: self._on_autotune_success(result, s, ref),
                on_finish=lambda snapshot, s=seq: self._on_autotune_finish(snapshot, s),
            )
        except Exception as exc:
            logger.exception("提交自动调参任务失败")
            self._emit_error(self.tr("自动调参失败"), exc)
            self.sig_autotune_failed.emit(str(exc))
            return False
        self._autotune_task_id = task_id
        self._autotune_doc_ref = doc_ref
        self.sig_autotune_state_changed.emit(True)
        return True

    def _on_autotune_success(self, result, seq: int, doc_ref: Document) -> None:
        if self.document is not doc_ref or seq != self._autotune_seq:
            logger.info("丢弃过期的智能调参结果: seq=%s", seq)
            return
        if not isinstance(result, AutoTuneResult):
            self.sig_autotune_failed.emit(self.tr("自动调参返回了无效结果"))
            return
        self._last_autotune_result = result
        self._applying_autotune = True
        try:
            self.set_params(result.params)
        finally:
            self._applying_autotune = False
        self.sig_autotune_finished.emit(result)
        self.sig_toast.emit("success", result.summary)
        # Always refresh preview after autotune, even when set_params() was a no-op
        # because the recommended parameters equal the current document parameters.
        if not self.is_analyzing:
            self._update_preview_state()
        self._maybe_auto_analyze()

    def _on_autotune_finish(self, snapshot: TaskSnapshot, seq: int) -> None:
        if snapshot.id != self._autotune_task_id:
            return
        self._autotune_task_id = None
        self._autotune_doc_ref = None
        self.sig_autotune_state_changed.emit(False)
        if snapshot.state == TaskState.FAILED:
            message = snapshot.error or self.tr("未知错误")
            self.sig_autotune_failed.emit(message)
        if self._auto_analyze_pending:
            self._maybe_auto_analyze()

    def cancel_autotune(self) -> None:
        if self._autotune_task_id is None:
            return
        self.task_manager.cancel(self._autotune_task_id)

    def undo_autotune(self) -> bool:
        doc = self.document
        if doc is None or self._params_before_autotune is None:
            return False
        previous = self._params_before_autotune.model_copy(deep=True)
        self._params_before_autotune = None
        self._last_autotune_result = None
        self._applying_autotune = True
        try:
            self.set_params(previous)
        finally:
            self._applying_autotune = False
        self.sig_autotune_undone.emit()
        self.sig_toast.emit("info", self.tr("已恢复到智能推荐前的参数"))
        return True

    def display_list(self):
        doc = self.document
        if doc is None:
            return None
        timebase = self.timebase
        if timebase is None:
            timebase = self._make_timebase(doc.data.source_meta, doc.data.calibration)
        if timebase is None:
            return None
        view = ViewState(
            selected_ids=frozenset(self.selection),
            filter_ids=self.filter_ids if self.filter_ids else None,
        )
        return build_display_list(
            doc.data.tracks,
            self.current_frame,
            doc.data.display,
            doc.data.calibration,
            timebase,
            view,
        )

    # ----- exports -------------------------------------------------------
    def submit_data_export(
        self,
        scope_ids: Iterable[int] | None,
        fmt: str | DataExportFormat,
        include_summary: bool,
        output_path: str | Path,
        *,
        frame_range: FrameRange | None | object = _UNSET,
    ) -> str | None:
        doc = self.document
        if doc is None:
            self.sig_error.emit("导出失败", "没有打开的文档")
            return None
        if self.timebase is None:
            self._update_timebase()
        if self.timebase is None:
            self.sig_error.emit("导出失败", "缺少时间轴信息")
            return None
        track_ids = None
        if scope_ids is not None:
            try:
                track_ids = tuple(int(i) for i in scope_ids)
            except Exception as exc:
                self._emit_error("导出失败", exc)
                return None
        try:
            effective_range = doc.data.frame_range if frame_range is _UNSET else frame_range
            options = DataExportOptions(
                output_path=Path(output_path),
                fmt=DataExportFormat(str(fmt.value if isinstance(fmt, DataExportFormat) else fmt)),
                track_ids=track_ids,
                include_summary=bool(include_summary),
                frame_range=effective_range,
            )
        except Exception as exc:
            self._emit_error("导出失败", exc)
            return None
        return self.export_controller.submit_data_export(doc.data.tracks, self.timebase, doc.data.calibration, options)

    def export_data(self, *args, **kwargs):
        return self.submit_data_export(*args, **kwargs)

    def build_video_options(self, **kwargs):
        return self._build_video_options(**kwargs)

    def _build_video_options(
        self,
        *,
        output_path: str | Path,
        frame_range: FrameRange | None = None,
        crop: ROI | None = None,
        use_export_roi: bool = True,
        scale: float = 1.0,
        render_overlay: bool = True,
        display: DisplaySettings | None = None,
        quality: str = "high",
        video_codec: str = "auto",
    ) -> VideoExportOptions | None:
        doc = self.document
        if doc is None:
            self.sig_error.emit("导出失败", "没有打开的文档")
            return None
        if self.is_read_only or doc.data.source_path is None:
            self.sig_error.emit("导出失败", "当前文档没有可用的源视频")
            return None
        meta = doc.data.source_meta
        count = meta.frame_count
        if count is None or count <= 0:
            self.sig_error.emit("导出失败", "视频帧信息尚未就绪")
            return None
        if frame_range is None:
            frame_range = FrameRange(0, int(count))
        if frame_range.end > count or frame_range.start < 0:
            self.sig_error.emit("导出失败", "导出帧范围无效")
            return None
        if crop is None and use_export_roi:
            crop = doc.data.export_roi
        display_snapshot = None
        tracks_snapshot = None
        calibration_snapshot = None
        timebase_snapshot = None
        fonts = None
        if render_overlay:
            display_snapshot = (display if display is not None else doc.data.display).model_copy(deep=True)
            tracks_snapshot = doc.data.tracks.copy()
            calibration_snapshot = doc.data.calibration
            if self.timebase is None:
                self._update_timebase()
            timebase_snapshot = self.timebase
            if timebase_snapshot is None:
                self.sig_error.emit("导出失败", "缺少时间轴信息")
                return None
            fonts = resolve_fonts(display_snapshot)
        fps = doc.data.calibration.fps_override or (meta.fps if meta.fps > 0 else Fraction(10, 1))
        return VideoExportOptions(
            source_path=Path(doc.data.source_path),
            output_path=Path(output_path),
            frame_range=frame_range,
            fps=fps,
            crop=crop,
            scale=float(scale),
            render_overlay=bool(render_overlay),
            display=display_snapshot,
            tracks=tracks_snapshot,
            calibration=calibration_snapshot,
            timebase=timebase_snapshot,
            video_codec=video_codec,
            quality=quality,
            resolved_fonts=fonts,
            filter_ids=self.filter_ids,
        )

    def submit_video_export(self, **kwargs) -> str | None:
        options = self._build_video_options(**kwargs)
        if options is None:
            return None
        return self.export_controller.submit_video_export(options)

    def shutdown(self) -> None:
        with contextlib.suppress(Exception):
            self.autosave_timer.stop()
        with contextlib.suppress(Exception):
            self.preview_controller.shutdown()
        with contextlib.suppress(Exception):
            self.metrics_controller.clear()
        with contextlib.suppress(Exception):
            self.task_manager.cancel_all(wait_ms=2000)
        with contextlib.suppress(Exception):
            self.frame_provider.shutdown()
        try:
            if self._owns_task_manager:
                self.task_manager.shutdown()
        except Exception:
            pass
