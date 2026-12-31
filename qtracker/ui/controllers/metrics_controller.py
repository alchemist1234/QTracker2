"""Background metrics computation with debounce and version-token validation."""

from __future__ import annotations

import contextlib
import logging

from PySide6.QtCore import QObject, QTimer, Signal

from qtracker.core.analysis import MotionAnalysisOptions, compute_metrics, compute_motion_stats
from qtracker.core.errors import QTrackerError
from qtracker.core.models import Calibration, TrackSet
from qtracker.core.timebase import TimeBase
from qtracker.engine.tasks import TaskManager, TaskState
from qtracker.ui.errors import user_message

logger = logging.getLogger(__name__)


class MetricsController(QObject):
    sig_metrics_updated = Signal(object)
    sig_motion_updated = Signal(object)
    sig_metrics_stale = Signal(object)
    sig_calculating_changed = Signal(bool)
    sig_error = Signal(str)

    def __init__(
        self,
        task_manager: TaskManager,
        parent: QObject | None = None,
        *,
        debounce_ms: int = 200,
    ):
        super().__init__(parent)
        self._task_manager = task_manager
        self._track_set: TrackSet | None = None
        self._timebase: TimeBase | None = None
        self._calibration: Calibration | None = None
        self._token = None
        self._metrics = None
        self._motion_stats = None
        self._active_task_id: str | None = None
        self._motion_task_id: str | None = None
        self._pending_inputs = False
        self._computing = False
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(max(0, int(debounce_ms)))
        self._debounce.timeout.connect(self._submit)
        self._retry = QTimer(self)
        self._retry.setSingleShot(True)
        self._retry.setInterval(25)
        self._retry.timeout.connect(self._submit)

    @property
    def metrics(self):
        return self._metrics

    @property
    def motion_stats(self):
        return self._motion_stats

    @property
    def is_calculating(self) -> bool:
        return self._computing

    @property
    def active_task_id(self) -> str | None:
        return self._active_task_id

    def set_inputs(
        self,
        track_set: TrackSet | None,
        timebase: TimeBase | None,
        calibration: Calibration | None,
        *,
        token=None,
        schedule: bool = True,
        debounce_ms: int | None = None,
    ) -> None:
        self._track_set = track_set.copy() if track_set is not None else None
        self._timebase = timebase
        self._calibration = calibration
        if track_set is None or len(track_set) == 0 or timebase is None or calibration is None:
            self._cancel_timers()
            if self._active_task_id is not None:
                with contextlib.suppress(Exception):
                    self._task_manager.cancel(self._active_task_id)
            self._cancel_motion_task()
            self._token = object()
            was_computing = self._computing
            self._computing = False
            if was_computing:
                self.sig_calculating_changed.emit(False)
            had_metrics = self._metrics is not None
            self._metrics = None
            self._motion_stats = None
            if had_metrics:
                self.sig_metrics_updated.emit(None)
                self.sig_motion_updated.emit(None)
            return
        if token is None:
            try:
                cal = (calibration.px_per_um, calibration.fps_override)
                tb = (
                    timebase.fps,
                    timebase.is_vfr,
                    timebase.meta.width,
                    timebase.meta.height,
                )
                token = (track_set.revision, cal, tb)
            except Exception:
                token = None
        self._token = token
        if schedule:
            self._pending_inputs = True
            if debounce_ms is not None:
                self._debounce.setInterval(max(0, int(debounce_ms)))
            self._debounce.start()

    def request_recompute(self, debounce_ms: int | None = None) -> None:
        if self._track_set is None or self._timebase is None or self._calibration is None:
            return
        if len(self._track_set) == 0:
            return
        self._pending_inputs = True
        if debounce_ms is not None:
            self._debounce.setInterval(max(0, int(debounce_ms)))
        self._debounce.start()

    def schedule(self, debounce_ms: int | None = None) -> None:
        self.request_recompute(debounce_ms)

    def recompute_now(self) -> None:
        self._debounce.stop()
        self._submit()

    def _cancel_motion_task(self) -> None:
        if self._motion_task_id is not None:
            with contextlib.suppress(Exception):
                self._task_manager.cancel(self._motion_task_id)
            self._motion_task_id = None

    def _safe_motion_stats(self, ts, tb, cal, ctx=None):
        try:
            if ctx is not None:
                ctx.check_cancelled()
            return compute_motion_stats(
                ts,
                tb,
                cal,
                MotionAnalysisOptions(
                    drift_correction=True,
                    compute_msd=True,
                    compute_diffusion=True,
                    compute_angle_distribution=False,
                    compute_vector_field=False,
                    compute_density_heatmap=False,
                ),
            )
        except Exception:
            logger.exception("运动统计计算失败")
            return None

    def _cancel_timers(self) -> None:
        self._debounce.stop()
        self._retry.stop()

    def _submit(self) -> None:
        if self._track_set is None or self._timebase is None or self._calibration is None:
            return
        if len(self._track_set) == 0:
            return
        self._pending_inputs = False
        if self._active_task_id is not None:
            snapshot = self._task_manager.get(self._active_task_id)
            if snapshot is not None and snapshot.state not in (
                TaskState.SUCCEEDED,
                TaskState.FAILED,
                TaskState.CANCELLED,
            ):
                self._task_manager.cancel(self._active_task_id)
                self._retry.start()
                return
            self._active_task_id = None
        track_clone = self._track_set.copy()
        timebase = self._timebase
        calibration = self._calibration
        token = self._token
        if not self._computing:
            self._computing = True
            self.sig_calculating_changed.emit(True)
        try:
            task_id = self._task_manager.submit(
                "metrics",
                self.tr("计算指标"),
                lambda ctx, ts=track_clone, tb=timebase, cal=calibration: compute_metrics(ts, tb, cal),
                exclusive_key="metrics",
                on_success=lambda result, tok=token: self._on_success(result, tok),
                on_finish=lambda snapshot: self._on_finish(snapshot),
            )
        except Exception as exc:
            from qtracker.engine.tasks import TaskConflictError

            if isinstance(exc, TaskConflictError):
                self._retry.start()
                return
            logger.warning("提交指标计算失败: %s", exc)
            self._computing = False
            self.sig_calculating_changed.emit(False)
            self.sig_error.emit(user_message(exc) if isinstance(exc, QTrackerError) else str(exc))
            return
        self._active_task_id = task_id

    def _on_success(self, result, token) -> None:
        if token != self._token:
            if self._metrics is not None:
                self.sig_metrics_stale.emit(self._metrics)
            return
        self._metrics = result
        self._motion_stats = None
        self.sig_metrics_updated.emit(self._metrics)
        self.sig_motion_updated.emit(None)
        self._schedule_motion_stats()

    def _schedule_motion_stats(self) -> None:
        if self._track_set is None or self._timebase is None or self._calibration is None:
            return
        if len(self._track_set) == 0:
            return
        self._cancel_motion_task()
        track_clone = self._track_set.copy()
        timebase = self._timebase
        calibration = self._calibration
        token = self._token
        try:
            task_id = self._task_manager.submit(
                "motion_stats",
                self.tr("运动统计"),
                lambda ctx, ts=track_clone, tb=timebase, cal=calibration: self._safe_motion_stats(ts, tb, cal),
                exclusive_key="motion_stats",
                replace_existing=True,
                on_success=lambda result, tok=token: self._on_motion_success(result, tok),
            )
            self._motion_task_id = task_id
        except Exception:
            logger.debug("提交运动统计任务失败", exc_info=True)

    def _on_motion_success(self, result, token) -> None:
        if token != self._token:
            return
        self._motion_stats = result
        self.sig_motion_updated.emit(result)

    def _on_finish(self, snapshot) -> None:
        if snapshot.id != self._active_task_id:
            return
        self._active_task_id = None
        if self._computing:
            self._computing = False
            self.sig_calculating_changed.emit(False)
        if snapshot.state == TaskState.FAILED:
            self.sig_metrics_stale.emit(self._metrics)
            self.sig_error.emit(snapshot.error or "指标计算失败")
        if self._debounce.isActive() or self._pending_inputs:
            self._retry.start()

    def clear(self) -> None:
        self._cancel_timers()
        if self._active_task_id is not None:
            with contextlib.suppress(Exception):
                self._task_manager.cancel(self._active_task_id)
        self._cancel_motion_task()
        was_computing = self._computing
        had_metrics = self._metrics is not None
        self._track_set = None
        self._timebase = None
        self._calibration = None
        self._metrics = None
        self._motion_stats = None
        self._token = object()
        self._computing = False
        if was_computing:
            self.sig_calculating_changed.emit(False)
        if had_metrics:
            self.sig_metrics_updated.emit(None)
            self.sig_motion_updated.emit(None)
