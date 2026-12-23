"""Debounced single-frame detection preview controller."""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from qtracker.engine.analysis_runner import run_preview
from qtracker.engine.tasks import TaskManager, TaskState

logger = logging.getLogger(__name__)
_FINAL_STATES = (TaskState.SUCCEEDED, TaskState.FAILED, TaskState.CANCELLED)


class PreviewController(QObject):
    sig_preview_ready = Signal(object)
    sig_preview_failed = Signal(str)
    sig_preview_cleared = Signal()
    sig_preview_busy = Signal(bool)

    def __init__(
        self,
        task_manager: TaskManager,
        parent: QObject | None = None,
        *,
        debounce_ms: int = 150,
        source_path: str | Path | None = None,
    ):
        super().__init__(parent)
        self._task_manager = task_manager
        self._source_path: Path | None = Path(source_path) if source_path is not None else None
        self._token = None
        self._seq = 0
        self._pending: dict | None = None
        self._active_task_id: str | None = None
        self._active_seq: int | None = None
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(max(0, int(debounce_ms)))
        self._debounce.timeout.connect(self._on_debounce)
        self._retry = QTimer(self)
        self._retry.setSingleShot(True)
        self._retry.setInterval(20)
        self._retry.timeout.connect(self._try_submit)

    @property
    def active_task_id(self) -> str | None:
        return self._active_task_id

    @property
    def token(self):
        return self._token

    def set_source_path(self, path: str | Path | None) -> None:
        self._source_path = Path(path) if path is not None else None

    def set_token(self, token) -> None:
        self._token = token

    def request_preview(
        self,
        frame: int,
        params,
        *,
        source_path: str | Path | None = None,
        token=None,
        include_mask: bool = True,
    ) -> None:
        if source_path is not None:
            self._source_path = Path(source_path)
        if token is not None:
            self._token = token
        self._seq += 1
        seq = self._seq
        if self._source_path is None or params is None:
            self.cancel()
            return
        self._pending = {
            "seq": seq,
            "frame": int(frame),
            "params": params,
            "source_path": self._source_path,
            "include_mask": bool(include_mask),
            "token": self._token,
        }
        self._debounce.start()

    def _on_debounce(self) -> None:
        self._try_submit()

    def _try_submit(self) -> None:
        if self._pending is None:
            return
        if self._active_task_id is not None:
            snapshot = self._task_manager.get(self._active_task_id)
            if snapshot is not None and snapshot.state not in _FINAL_STATES:
                self._task_manager.cancel(self._active_task_id)
                self._retry.start()
                return
            self._active_task_id = None
        request = self._pending
        self._pending = None
        if request is None:
            return
        if request["seq"] != self._seq:
            return
        seq = request["seq"]
        self._active_seq = seq
        try:
            task_id = self._task_manager.submit(
                "preview",
                self.tr("参数预览"),
                lambda ctx, req=request: run_preview(
                    ctx,
                    source_path=req["source_path"],
                    frame_index=req["frame"],
                    params=req["params"].model_copy(deep=True),
                    include_mask=req["include_mask"],
                ),
                exclusive_key="preview",
                on_success=lambda result, s=seq, req=request: self._on_success(result, s, req),
                on_finish=lambda snapshot, s=seq: self._on_finish(snapshot, s),
            )
        except Exception as exc:
            logger.warning("提交预览任务失败: %s", exc)
            if seq == self._seq:
                self.sig_preview_failed.emit(str(exc))
            self._active_seq = None
            if self._pending is not None:
                self._retry.start()
            return
        self._active_task_id = task_id
        self.sig_preview_busy.emit(True)

    def _on_success(self, result, seq: int, request: dict) -> None:
        if seq != self._seq or request["token"] != self._token:
            return
        self.sig_preview_ready.emit(result)

    def _on_finish(self, snapshot, seq: int) -> None:
        if snapshot.id == self._active_task_id:
            self._active_task_id = None
            self._active_seq = None
            self.sig_preview_busy.emit(False)
        if (
            snapshot.state == TaskState.FAILED
            and seq == self._seq
            and self._pending is None
        ):
            self.sig_preview_failed.emit(snapshot.error or "预览失败")
        if self._pending is not None and not self._debounce.isActive() and not self._retry.isActive():
            self._retry.start()

    def cancel(self) -> None:
        self._seq += 1
        self._pending = None
        self._debounce.stop()
        self._retry.stop()
        if self._active_task_id is not None:
            try:
                self._task_manager.cancel(self._active_task_id)
            except Exception:
                pass
        self.sig_preview_cleared.emit()

    def shutdown(self) -> None:
        self.cancel()
        self._debounce.stop()
        self._retry.stop()
