"""Regression tests for TaskCenter incremental updates and scroll stability."""

from __future__ import annotations

from qtracker.engine.tasks import TaskManager, TaskSnapshot, TaskState
from qtracker.ui.panels.task_center import TaskCenter


def _snapshot(idx: int, progress: float = 0.5) -> TaskSnapshot:
    return TaskSnapshot(
        id=f"task-{idx}",
        kind="analysis",
        title=f"任务 {idx}",
        state=TaskState.RUNNING if idx == 0 else TaskState.SUCCEEDED,
        progress=progress,
        message="",
        started_at=float(idx),
        finished_at=None if idx == 0 else float(idx) + 1.0,
        error=None,
    )


def test_task_center_progress_updates_keep_item_and_scroll(qapp):
    manager = TaskManager(max_workers=1)
    snapshots = [_snapshot(i) for i in range(20)]
    manager.tasks_snapshot = lambda: list(snapshots)  # type: ignore[method-assign]
    manager.active = lambda: []  # type: ignore[method-assign]
    center = TaskCenter(manager)
    try:
        center.resize(260, 120)
        center.show()
        center.refresh()
        center.list_widget.setCurrentRow(3)
        selected_id = center.selected_task_id()
        item = center.list_widget.item(0)
        bar = center.list_widget.verticalScrollBar()
        bar.setValue(4)
        saved_scroll = bar.value()
        assert center.list_widget.count() == 20

        # Progress/text change for an existing task must update in place.
        snapshots[0] = _snapshot(0, progress=0.9)
        center.refresh()
        assert center.list_widget.item(0) is item
        assert "90%" in item.text()
        assert bar.value() == saved_scroll
        assert center.selected_task_id() == selected_id

        # Structural change still preserves selection and scroll position.
        snapshots.append(_snapshot(20))
        center.refresh()
        assert center.list_widget.count() == 21
        assert center.selected_task_id() == selected_id
        assert bar.value() == min(saved_scroll, bar.maximum())
    finally:
        center.close()
        manager.shutdown()
