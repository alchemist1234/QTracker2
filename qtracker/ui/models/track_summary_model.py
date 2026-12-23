"""Track summary table model."""

from __future__ import annotations

from typing import Iterable

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt

from qtracker.core.analysis.metrics import MetricsResult


class TrackSummaryModel(QAbstractTableModel):
    def __init__(self, parent=None, *, metrics: MetricsResult | None = None):
        parent_obj = parent
        data_metrics = metrics
        if isinstance(parent, MetricsResult):
            data_metrics = parent
            parent_obj = None
        super().__init__(parent_obj)
        self._metrics: MetricsResult | None = None
        self._summaries: list = []
        self._scope_ids: frozenset[int] | None = None
        self._sort_column = 0
        self._sort_order = Qt.SortOrder.AscendingOrder
        if data_metrics is not None:
            self.set_metrics(data_metrics)

    def set_metrics(self, metrics: MetricsResult | None) -> None:
        self.beginResetModel()
        self._metrics = metrics
        self._rebuild()
        self.endResetModel()

    def set_scope(self, ids: Iterable[int] | None) -> None:
        self.beginResetModel()
        self._scope_ids = None if ids is None else frozenset(int(i) for i in ids)
        self._rebuild()
        self.endResetModel()

    def _rebuild(self) -> None:
        if self._metrics is None:
            self._summaries = []
            return
        values = list(self._metrics.summaries.values())
        if self._scope_ids is not None:
            values = [s for s in values if s.track_id in self._scope_ids]
        self._summaries = values
        self._apply_sort()

    def _apply_sort(self) -> None:
        col = self._sort_column
        reverse = self._sort_order == Qt.SortOrder.DescendingOrder
        def key(s):
            if col == 0:
                return s.track_id
            if col == 1:
                return s.n_obs
            if col == 2:
                return s.first_frame
            if col == 3:
                return s.last_frame
            if col == 4:
                return s.duration_s
            if col == 5:
                return s.path_length
            if col == 6:
                return s.net_displacement
            if col == 7:
                return s.mean_speed if s.mean_speed == s.mean_speed else float("-inf")
            if col == 8:
                return s.median_speed if s.median_speed == s.median_speed else float("-inf")
            if col == 9:
                return s.max_speed if s.max_speed == s.max_speed else float("-inf")
            return s.track_id
        self._summaries.sort(key=key, reverse=reverse)

    def sort(self, column: int, order: Qt.SortOrder = Qt.SortOrder.AscendingOrder) -> None:
        if column < 0 or column >= self.columnCount():
            return
        self.layoutAboutToBeChanged.emit()
        self._sort_column = int(column)
        self._sort_order = order
        self._apply_sort()
        self.layoutChanged.emit()

    def _headers(self) -> list[str]:
        m = self._metrics
        space = m.units.space if m else "um"
        speed = m.units.speed if m else "um/s"
        dist = m.units.distance if m else "um"
        return [
            self.tr("粒子 ID"),
            self.tr("观测数"),
            self.tr("首帧"),
            self.tr("末帧"),
            self.tr("持续时间 (s)"),
            self.tr("路程 ({unit})").format(unit=dist),
            self.tr("净位移 ({unit})").format(unit=dist),
            self.tr("平均速度 ({unit})").format(unit=speed),
            self.tr("中位速度 ({unit})").format(unit=speed),
            self.tr("最大速度 ({unit})").format(unit=speed),
        ]

    def rowCount(self, parent=None) -> int:
        if parent is not None and parent.isValid():
            return 0
        return len(self._summaries)

    def columnCount(self, parent=None) -> int:
        return 10

    def headerData(self, section, orientation, role=None):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            headers = self._headers()
            if 0 <= section < len(headers):
                return headers[section]
        return None

    def summary_at(self, row: int):
        if 0 <= row < len(self._summaries):
            return self._summaries[row]
        return None

    def row_for_track_id(self, track_id: int) -> int:
        for row, summary in enumerate(self._summaries):
            if summary.track_id == int(track_id):
                return row
        return -1

    def data(self, index: QModelIndex, role=None):
        if not index.isValid() or index.row() >= len(self._summaries):
            return None
        s = self._summaries[index.row()]
        col = index.column()
        if role in (None, Qt.ItemDataRole.DisplayRole):
            if col == 0:
                return s.track_id
            if col == 1:
                return s.n_obs
            if col == 2:
                return s.first_frame + 1
            if col == 3:
                return s.last_frame + 1
            if col == 4:
                return s.duration_s
            if col == 5:
                return s.path_length
            if col == 6:
                return s.net_displacement
            if col == 7:
                return s.mean_speed if s.mean_speed == s.mean_speed else "—"
            if col == 8:
                return s.median_speed if s.median_speed == s.median_speed else "—"
            if col == 9:
                return s.max_speed if s.max_speed == s.max_speed else "—"
        if role == Qt.ItemDataRole.UserRole:
            return s.track_id
        return None
