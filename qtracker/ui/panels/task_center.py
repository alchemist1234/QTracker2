"""Task center dock listing active and recent background tasks."""

from __future__ import annotations

import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDockWidget,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from qtracker.engine.tasks import TaskManager, TaskSnapshot, TaskState


class TaskCenter(QDockWidget):
    def __init__(self, task_manager: TaskManager | None = None, parent: QWidget | None = None):
        super().__init__(self.tr("任务中心"), parent)
        self.setObjectName("task_center")
        self._task_manager: TaskManager | None = None
        content = QWidget(self)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(4, 4, 4, 4)
        self.list_widget = QListWidget(content)
        self.list_widget.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        layout.addWidget(self.list_widget, 1)
        row = QHBoxLayout()
        self.cancel_button = QPushButton(self.tr("取消任务"), content)
        self.clear_button = QPushButton(self.tr("清除已完成"), content)
        self.close_button = QPushButton(self.tr("关闭"), content)
        row.addWidget(self.cancel_button)
        row.addWidget(self.clear_button)
        row.addStretch(1)
        row.addWidget(self.close_button)
        layout.addLayout(row)
        self.setWidget(content)
        self.cancel_button.clicked.connect(self._cancel_selected)
        self.clear_button.clicked.connect(self.clear_finished)
        self.close_button.clicked.connect(self.hide)
        if task_manager is not None:
            self.set_task_manager(task_manager)

    def set_task_manager(self, task_manager: TaskManager) -> None:
        if self._task_manager is not None:
            for sig in (
                self._task_manager.sig_task_added,
                self._task_manager.sig_task_updated,
                self._task_manager.sig_task_finished,
            ):
                try:
                    sig.disconnect(self._on_task_signal)
                except Exception:
                    pass
        self._task_manager = task_manager
        task_manager.sig_task_added.connect(self._on_task_signal)
        task_manager.sig_task_updated.connect(self._on_task_signal)
        task_manager.sig_task_finished.connect(self._on_task_signal)
        self.refresh()

    def _on_task_signal(self, _snapshot) -> None:
        self.refresh()

    def visible_tasks(self) -> list[TaskSnapshot]:
        if self._task_manager is None:
            return []
        return self._task_manager.tasks_snapshot()

    def tasks_snapshot(self) -> list[TaskSnapshot]:
        return self.visible_tasks()

    def refresh(self) -> None:
        selected = self.selected_task_id()
        self.list_widget.clear()
        if self._task_manager is None:
            return
        state_names = {
            TaskState.QUEUED: self.tr("排队"),
            TaskState.RUNNING: self.tr("运行"),
            TaskState.CANCELLING: self.tr("取消中"),
            TaskState.SUCCEEDED: self.tr("完成"),
            TaskState.FAILED: self.tr("失败"),
            TaskState.CANCELLED: self.tr("已取消"),
        }
        for snapshot in self._task_manager.tasks_snapshot():
            progress = "" if snapshot.progress is None else f" {int(snapshot.progress * 100)}%"
            duration = ""
            if snapshot.finished_at is not None:
                duration = f" · {max(0.0, snapshot.finished_at - snapshot.started_at):.1f}s"
            text = f"{snapshot.title} [{snapshot.kind}] · {state_names.get(snapshot.state, snapshot.state.value)}{progress}{duration}"
            if snapshot.error:
                text += f" · {snapshot.error}"
            item = QListWidgetItem(text)
            if snapshot.error:
                try:
                    from qtracker import app_paths
                    log_dir_label = self.tr("日志目录")
                    item.setToolTip(f"{snapshot.error}\n{log_dir_label}：{app_paths.logs_dir()}")
                except Exception:
                    item.setToolTip(str(snapshot.error))
            item.setData(Qt.ItemDataRole.UserRole, snapshot.id)
            item.setData(Qt.ItemDataRole.UserRole + 1, snapshot.state.value)
            self.list_widget.addItem(item)
            if snapshot.id == selected:
                self.list_widget.setCurrentItem(item)
        self.cancel_button.setEnabled(bool(self._task_manager.active()))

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
