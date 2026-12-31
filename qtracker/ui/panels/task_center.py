"""Task center dock listing active and recent background tasks."""

from __future__ import annotations

import contextlib

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from qtracker.engine.tasks import TaskManager, TaskSnapshot, TaskState


class TaskCenter(QWidget):
    sig_close_requested = Signal()

    def __init__(self, task_manager: TaskManager | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("task_center")
        self._task_manager: TaskManager | None = None
        self._items: dict[str, QListWidgetItem] = {}
        self._dirty = False
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(120)
        self._refresh_timer.timeout.connect(self.refresh)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        self.list_widget = QListWidget(self)
        self.list_widget.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        layout.addWidget(self.list_widget, 1)
        row = QHBoxLayout()
        self.cancel_button = QPushButton(self.tr("取消任务"), self)
        self.clear_button = QPushButton(self.tr("清除已完成"), self)
        self.close_button = QPushButton(self.tr("隐藏面板"), self)
        row.addWidget(self.cancel_button)
        row.addWidget(self.clear_button)
        row.addStretch(1)
        row.addWidget(self.close_button)
        layout.addLayout(row)
        self.cancel_button.clicked.connect(self._cancel_selected)
        self.clear_button.clicked.connect(self.clear_finished)
        self.close_button.clicked.connect(self.sig_close_requested.emit)
        if task_manager is not None:
            self.set_task_manager(task_manager)

    def set_task_manager(self, task_manager: TaskManager) -> None:
        if self._task_manager is not None:
            for sig in (
                self._task_manager.sig_task_added,
                self._task_manager.sig_task_updated,
                self._task_manager.sig_task_finished,
            ):
                with contextlib.suppress(Exception):
                    sig.disconnect(self._on_task_signal)
        self._task_manager = task_manager
        task_manager.sig_task_added.connect(self._on_task_signal)
        task_manager.sig_task_updated.connect(self._on_task_signal)
        task_manager.sig_task_finished.connect(self._on_task_signal)
        self._refresh_timer.stop()
        self._dirty = False
        self._items.clear()
        self.list_widget.clear()
        self.refresh()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._dirty:
            self.refresh()

    def _on_task_signal(self, _snapshot) -> None:
        self._dirty = True
        if not self.isVisible():
            return
        if not self._refresh_timer.isActive():
            self._refresh_timer.start()

    def visible_tasks(self) -> list[TaskSnapshot]:
        if self._task_manager is None:
            return []
        return self._task_manager.tasks_snapshot()

    def tasks_snapshot(self) -> list[TaskSnapshot]:
        return self.visible_tasks()

    def _state_names(self) -> dict[TaskState, str]:
        return {
            TaskState.QUEUED: self.tr("排队"),
            TaskState.RUNNING: self.tr("运行"),
            TaskState.CANCELLING: self.tr("取消中"),
            TaskState.SUCCEEDED: self.tr("完成"),
            TaskState.FAILED: self.tr("失败"),
            TaskState.CANCELLED: self.tr("已取消"),
        }

    def _populate_item(self, item: QListWidgetItem, snapshot: TaskSnapshot, state_names: dict[TaskState, str]) -> None:
        progress = "" if snapshot.progress is None else f" {int(snapshot.progress * 100)}%"
        duration = ""
        if snapshot.finished_at is not None:
            duration = f" · {max(0.0, snapshot.finished_at - snapshot.started_at):.1f}s"
        text = f"{snapshot.title} [{snapshot.kind}] · {state_names.get(snapshot.state, snapshot.state.value)}{progress}{duration}"
        if snapshot.error:
            text += f" · {snapshot.error}"
        if item.text() != text:
            item.setText(text)
        tooltip = ""
        if snapshot.error:
            try:
                from qtracker import app_paths

                log_dir_label = self.tr("日志目录")
                tooltip = f"{snapshot.error}\n{log_dir_label}：{app_paths.logs_dir()}"
            except Exception:
                tooltip = str(snapshot.error)
        if item.toolTip() != tooltip:
            item.setToolTip(tooltip)
        if item.data(Qt.ItemDataRole.UserRole) != snapshot.id:
            item.setData(Qt.ItemDataRole.UserRole, snapshot.id)
        state_value = snapshot.state.value
        if item.data(Qt.ItemDataRole.UserRole + 1) != state_value:
            item.setData(Qt.ItemDataRole.UserRole + 1, state_value)

    def refresh(self) -> None:
        self._refresh_timer.stop()
        self._dirty = False
        if self._task_manager is None:
            return
        snapshots = self._task_manager.tasks_snapshot()
        desired_ids = [snapshot.id for snapshot in snapshots]
        existing_ids = [
            self.list_widget.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list_widget.count())
        ]
        state_names = self._state_names()

        if desired_ids == existing_ids:
            # Fast path: progress updates only change text/data, never rebuild or scroll.
            for snapshot in snapshots:
                item = self._items.get(snapshot.id)
                if item is not None:
                    self._populate_item(item, snapshot, state_names)
            self._update_buttons()
            return

        selected_id = self.selected_task_id()
        v_bar = self.list_widget.verticalScrollBar()
        h_bar = self.list_widget.horizontalScrollBar()
        scroll_y = v_bar.value()
        scroll_x = h_bar.value()
        self.list_widget.blockSignals(True)
        self.list_widget.setUpdatesEnabled(False)
        try:
            self.list_widget.clear()
            self._items.clear()
            for snapshot in snapshots:
                item = QListWidgetItem()
                self._populate_item(item, snapshot, state_names)
                self.list_widget.addItem(item)
                self._items[snapshot.id] = item
            if selected_id is not None and selected_id in self._items:
                self.list_widget.setCurrentItem(self._items[selected_id])
        finally:
            self.list_widget.setUpdatesEnabled(True)
            self.list_widget.blockSignals(False)
        self.list_widget.executeDelayedItemsLayout()
        v_bar.setValue(min(scroll_y, v_bar.maximum()))
        h_bar.setValue(min(scroll_x, h_bar.maximum()))

        def _restore_scroll() -> None:
            with contextlib.suppress(RuntimeError):
                v_bar.setValue(min(scroll_y, v_bar.maximum()))
                h_bar.setValue(min(scroll_x, h_bar.maximum()))

        QTimer.singleShot(0, _restore_scroll)
        self._update_buttons()

    def _update_buttons(self) -> None:
        self.cancel_button.setEnabled(bool(self._task_manager.active()) if self._task_manager is not None else False)

    def selected_task_id(self) -> str | None:
        item = self.list_widget.currentItem()
        if item is None:
            return None
        return item.data(Qt.ItemDataRole.UserRole)

    def _cancel_selected(self) -> None:
        if self._task_manager is None:
            return
        tid = self.selected_task_id()
        if tid:
            self._task_manager.cancel(tid)

    def clear_finished(self) -> int:
        if self._task_manager is None:
            return 0
        count = self._task_manager.remove_finished()
        self.refresh()
        return count
