"""Background task manager with progress, cancellation and main-thread callbacks."""

from __future__ import annotations

import itertools
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from enum import Enum
from typing import Any, Callable

from PySide6.QtCore import QObject, Qt, Signal, Slot

from qtracker.core.errors import OperationCancelled, QTrackerError

logger = logging.getLogger(__name__)


class TaskConflictError(QTrackerError):
    """Raised when submitting with an exclusive_key that is already active."""


class TaskState(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    CANCELLING = "cancelling"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


_ACTIVE_STATES = (TaskState.QUEUED, TaskState.RUNNING, TaskState.CANCELLING)
_FINAL_STATES = (TaskState.SUCCEEDED, TaskState.FAILED, TaskState.CANCELLED)


@dataclass(frozen=True)
class TaskSnapshot:
    id: str
    kind: str
    title: str
    state: TaskState
    progress: float | None
    message: str
    started_at: float
    finished_at: float | None
    error: str | None


class TaskContext:
    """Cooperative cancellation and progress context passed to task functions."""

    def __init__(self, manager: "TaskManager", task_id: str, cancel_event: threading.Event):
        self._manager = manager
        self.task_id = task_id
        self.cancel_event = cancel_event

    @property
    def cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise OperationCancelled("任务已取消")

    def report(self, progress: float | None, message: str = "") -> None:
        self._manager._report_progress(self.task_id, progress, message)


@dataclass
class _TaskRecord:
    snapshot: TaskSnapshot
    fn: Callable[[TaskContext], Any]
    exclusive_key: str | None
    cancel_event: threading.Event
    on_success: Callable[[Any], None] | None = None
    on_finish: Callable[[TaskSnapshot], None] | None = None
    future: Any = None
    last_emit_monotonic: float = 0.0
    finalized: bool = False


class TaskManager(QObject):
    """Runs callables on a bounded thread pool and reports snapshots to the UI thread."""

    sig_task_added = Signal(object)
    sig_task_updated = Signal(object)
    sig_task_finished = Signal(object)
    _sig_dispatch = Signal(object)

    def __init__(
        self, parent: QObject | None = None, max_workers: int = 3, history_limit: int = 20
    ):
        super().__init__(parent)
        if max_workers <= 0:
            raise ValueError("max_workers 必须 >= 1")
        self._history_limit = max(1, int(history_limit))
        self._lock = threading.RLock()
        self._condition = threading.Condition(self._lock)
        self._tasks: dict[str, _TaskRecord] = {}
        self._counter = itertools.count(1)
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="qtracker-task"
        )
        self._shutdown = False
        self._sig_dispatch.connect(self._on_dispatch, Qt.ConnectionType.QueuedConnection)

    # ----- public API ----------------------------------------------------
    def submit(
        self,
        kind: str,
        title: str,
        fn: Callable[[TaskContext], Any],
        *,
        exclusive_key: str | None = None,
        replace_existing: bool = False,
        on_success: Callable[[Any], None] | None = None,
        on_finish: Callable[[TaskSnapshot], None] | None = None,
    ) -> str:
        if not callable(fn):
            raise TypeError("任务函数必须可调用")
        with self._lock:
            if self._shutdown:
                raise RuntimeError("TaskManager 已关闭")
            conflicting_ids: list[str] = []
            if exclusive_key is not None:
                for record in self._tasks.values():
                    if (
                        record.exclusive_key == exclusive_key
                        and record.snapshot.state in _ACTIVE_STATES
                        and not record.finalized
                    ):
                        if not replace_existing:
                            raise TaskConflictError(
                                f"已有使用 exclusive_key={exclusive_key!r} 的任务正在运行"
                            )
                        conflicting_ids.append(record.snapshot.id)
            # Cancel conflicting tasks while still holding the re-entrant lock so
            # two concurrent replace_existing submissions cannot both insert.
            for conflicting_id in conflicting_ids:
                self.cancel(conflicting_id)
            if self._shutdown:
                raise RuntimeError("TaskManager 已关闭")
            task_id = f"task-{next(self._counter)}"
            now = time.time()
            snapshot = TaskSnapshot(
                id=task_id,
                kind=str(kind),
                title=str(title),
                state=TaskState.QUEUED,
                progress=0.0,
                message="排队中",
                started_at=now,
                finished_at=None,
                error=None,
            )
            record = _TaskRecord(
                snapshot=snapshot,
                fn=fn,
                exclusive_key=exclusive_key,
                cancel_event=threading.Event(),
                on_success=on_success,
                on_finish=on_finish,
                last_emit_monotonic=time.monotonic(),
            )
            self._tasks[task_id] = record
            try:
                record.future = self._executor.submit(self._run_task, task_id)
            except Exception:
                self._tasks.pop(task_id, None)
                raise
            self._dispatch(("added", snapshot))
            self._condition.notify_all()
            return task_id

    def cancel(self, task_id: str) -> bool:
        should_finalize = False
        with self._lock:
            record = self._tasks.get(task_id)
            if record is None or record.finalized:
                return False
            if record.snapshot.state in _FINAL_STATES:
                return False
            record.cancel_event.set()
            state = record.snapshot.state
            if state == TaskState.QUEUED and record.future is not None:
                if record.future.cancel():
                    should_finalize = True
                else:
                    record.snapshot = replace(
                        record.snapshot, state=TaskState.CANCELLING, message="取消中"
                    )
                    self._dispatch(("update", record.snapshot))
            elif state in (TaskState.QUEUED, TaskState.RUNNING):
                record.snapshot = replace(
                    record.snapshot, state=TaskState.CANCELLING, message="取消中"
                )
                self._dispatch(("update", record.snapshot))
            self._condition.notify_all()
        if should_finalize:
            self._finalize_task(task_id, TaskState.CANCELLED)
        return True

    def cancel_all(self, wait_ms: int = 3000) -> bool:
        with self._lock:
            active_ids = [
                task_id
                for task_id, record in self._tasks.items()
                if record.snapshot.state in _ACTIVE_STATES or not record.finalized
            ]
        for task_id in active_ids:
            self.cancel(task_id)
        deadline = time.monotonic() + max(0, wait_ms) / 1000.0
        with self._condition:
            while True:
                active = [
                    task_id
                    for task_id, record in self._tasks.items()
                    if not record.finalized and record.snapshot.state in _ACTIVE_STATES
                ]
                if not active:
                    return True
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._condition.wait(min(remaining, 0.05))

    def get(self, task_id: str) -> TaskSnapshot | None:
        with self._lock:
            record = self._tasks.get(task_id)
            return record.snapshot if record is not None else None

    def active(self) -> list[TaskSnapshot]:
        with self._lock:
            snapshots = [
                record.snapshot
                for record in self._tasks.values()
                if record.snapshot.state in _ACTIVE_STATES and not record.finalized
            ]
        return sorted(snapshots, key=lambda s: s.started_at)

    def tasks_snapshot(self) -> list[TaskSnapshot]:
        """Return active task snapshots followed by recent finished tasks (newest first)."""
        with self._lock:
            active = [
                record.snapshot
                for record in self._tasks.values()
                if not record.finalized and record.snapshot.state in _ACTIVE_STATES
            ]
            finished = [
                record.snapshot
                for record in self._tasks.values()
                if record.finalized
                or record.snapshot.state in _FINAL_STATES
            ]
        active.sort(key=lambda s: s.started_at)
        finished.sort(key=lambda s: (s.finished_at or 0.0), reverse=True)
        return active + finished[: self._history_limit]

    def history(self, limit: int | None = None) -> list[TaskSnapshot]:
        snapshots = self.tasks_snapshot()
        if limit is None:
            return snapshots
        active = [s for s in snapshots if s.state in _ACTIVE_STATES]
        finished = [s for s in snapshots if s.state not in _ACTIVE_STATES]
        return active + finished[: max(0, int(limit))]

    def recent_tasks(self, limit: int = 20) -> list[TaskSnapshot]:
        return self.history(limit)

    def remove_finished(self) -> int:
        removed = 0
        with self._lock:
            finished_ids = [
                task_id
                for task_id, record in self._tasks.items()
                if record.finalized or record.snapshot.state in _FINAL_STATES
            ]
            for task_id in finished_ids:
                self._tasks.pop(task_id, None)
                removed += 1
        return removed

    def shutdown(self) -> None:
        with self._lock:
            self._shutdown = True
            self._condition.notify_all()
        self.cancel_all(wait_ms=2000)
        self._executor.shutdown(wait=True, cancel_futures=True)

    # ----- internals -----------------------------------------------------
    def _dispatch(self, event: tuple) -> None:
        # Emitting a queued signal guarantees delivery on the TaskManager thread.
        if self._shutdown:
            return
        self._sig_dispatch.emit(event)

    @Slot(object)
    def _on_dispatch(self, event: tuple) -> None:
        if self._shutdown:
            return
        kind = event[0]
        if kind == "added":
            self.sig_task_added.emit(event[1])
        elif kind == "update":
            self.sig_task_updated.emit(event[1])
        elif kind == "finished":
            _, snapshot, result, on_success, on_finish, succeeded = event
            self.sig_task_updated.emit(snapshot)
            self.sig_task_finished.emit(snapshot)
            if succeeded and on_success is not None:
                try:
                    on_success(result)
                except Exception:
                    logger.exception("任务成功回调执行失败: %s", snapshot.id)
            if on_finish is not None:
                try:
                    on_finish(snapshot)
                except Exception:
                    logger.exception("任务结束回调执行失败: %s", snapshot.id)

    def _run_task(self, task_id: str) -> None:
        should_cancel = False
        context = None
        while True:
            with self._lock:
                record = self._tasks.get(task_id)
                if record is None or record.finalized:
                    return
                if record.cancel_event.is_set():
                    should_cancel = True
                    break
                if record.exclusive_key is not None:
                    conflict = any(
                        other is not record
                        and other.exclusive_key == record.exclusive_key
                        and not other.finalized
                        and other.snapshot.state in _ACTIVE_STATES
                        for other in self._tasks.values()
                    )
                    if conflict:
                        self._condition.wait(0.05)
                        continue
                record.snapshot = replace(
                    record.snapshot,
                    state=TaskState.RUNNING,
                    message="运行中",
                    started_at=time.time(),
                )
                record.last_emit_monotonic = time.monotonic()
                self._dispatch(("update", record.snapshot))
                context = TaskContext(self, task_id, record.cancel_event)
                break
        if should_cancel:
            self._finalize_task(task_id, TaskState.CANCELLED)
            return

        try:
            result = record.fn(context)
        except OperationCancelled:
            self._finalize_task(task_id, TaskState.CANCELLED)
        except Exception as exc:
            logger.exception("后台任务执行失败: %s (%s)", task_id, record.snapshot.title)
            self._finalize_task(
                task_id,
                TaskState.FAILED,
                error=f"{type(exc).__name__}: {exc}",
            )
        else:
            if record.cancel_event.is_set():
                self._finalize_task(task_id, TaskState.CANCELLED)
            else:
                self._finalize_task(task_id, TaskState.SUCCEEDED, result=result)

    def _report_progress(self, task_id: str, progress: float | None, message: str) -> None:
        now = time.monotonic()
        with self._lock:
            record = self._tasks.get(task_id)
            if record is None or record.finalized:
                return
            if record.snapshot.state not in (TaskState.RUNNING, TaskState.CANCELLING):
                return
            previous = record.snapshot
            new_progress = previous.progress
            if progress is not None:
                try:
                    value = float(progress)
                except (TypeError, ValueError):
                    value = None
                if value is not None:
                    value = max(0.0, min(1.0, value))
                    if new_progress is None or value >= new_progress:
                        new_progress = value
            new_message = message if message else previous.message
            snapshot = replace(previous, progress=new_progress, message=new_message)
            record.snapshot = snapshot
            should_emit = (
                now - record.last_emit_monotonic >= 0.05
                or new_message != previous.message
            )
            if should_emit:
                record.last_emit_monotonic = now
                self._dispatch(("update", snapshot))

    def _finalize_task(
        self,
        task_id: str,
        state: TaskState,
        *,
        result: Any = None,
        error: str | None = None,
    ) -> None:
        with self._lock:
            record = self._tasks.get(task_id)
            if record is None or record.finalized:
                return
            record.finalized = True
            previous = record.snapshot
            if state == TaskState.SUCCEEDED:
                message = (
                    previous.message
                    if previous.message and previous.message not in ("排队中", "运行中")
                    else "完成"
                )
                progress = 1.0
            elif state == TaskState.CANCELLED:
                message = "已取消"
                progress = previous.progress
            else:
                message = "失败"
                progress = previous.progress
            snapshot = replace(
                previous,
                state=state,
                progress=progress,
                message=message,
                finished_at=time.time(),
                error=error,
            )
            record.snapshot = snapshot
            on_success = record.on_success if state == TaskState.SUCCEEDED else None
            on_finish = record.on_finish
            succeeded = state == TaskState.SUCCEEDED
            # Release heavy closures/future references; history only keeps snapshots.
            record.fn = None
            record.on_success = None
            record.on_finish = None
            record.future = None
            self._dispatch(("finished", snapshot, result, on_success, on_finish, succeeded))
            self._condition.notify_all()
