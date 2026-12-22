"""Particle list model backed by TrackSet and optional MetricsResult."""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QColor

from qtracker.core.analysis.metrics import MetricsResult
from qtracker.core.models import TrackSet


class ParticleListModel(QAbstractTableModel):
    HEADERS = ["ID", "观测数", "首帧", "末帧", "手工", "平均速度"]

    def __init__(self, parent=None, *, track_set: TrackSet | None = None, metrics: MetricsResult | None = None):
        parent_obj = parent
        data_ts = track_set
        if isinstance(parent, TrackSet):
            data_ts = parent
            parent_obj = None
        super().__init__(parent_obj)
        self._track_set: TrackSet | None = None
        self._metrics: MetricsResult | None = metrics
        self._ids: list[int] = []
        self._filter_ids: frozenset[int] | None = None
        self._particle_colors = ["#00FF00"]
        self._sort_column = 0
        self._sort_order = Qt.SortOrder.AscendingOrder
        if data_ts is not None:
            self.set_track_set(data_ts, metrics=metrics)

    @property
    def track_set(self) -> TrackSet | None:
        return self._track_set

    @property
    def filtered_ids(self) -> list[int]:
        return list(self._ids)

    def set_particle_colors(self, colors) -> None:
        self._particle_colors = list(colors) if colors else ["#00FF00"]
        if self._ids:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self._ids) - 1, len(self.HEADERS) - 1),
                [Qt.ItemDataRole.ForegroundRole],
            )

    def _color_for_track(self, tid: int) -> QColor:
        return QColor(self._particle_colors[(tid - 1) % len(self._particle_colors)])

    def set_track_set(
        self,
        track_set: TrackSet | None,
        filter_ids=None,
        metrics: MetricsResult | None = None,
    ) -> None:
        self._track_set = track_set
        if filter_ids is not None:
            self._filter_ids = frozenset(int(i) for i in filter_ids) or None
        self._metrics = metrics
        self._rebuild()

    def set_data(self, track_set, metrics=None, filter_ids=None) -> None:
        self.set_track_set(track_set, filter_ids=filter_ids, metrics=metrics)

    def set_tracks(self, track_set, metrics=None, filter_ids=None) -> None:
        self.set_track_set(track_set, filter_ids=filter_ids, metrics=metrics)

    def set_metrics(self, metrics: MetricsResult | None) -> None:
        self._metrics = metrics
        self._rebuild()

    def set_filter_ids(self, filter_ids) -> None:
        if filter_ids is None:
            self._filter_ids = None
        else:
            values = frozenset(int(i) for i in filter_ids)
            self._filter_ids = values or None
        self._rebuild()

    def _rebuild(self) -> None:
        self.beginResetModel()
        if self._track_set is None:
            self._ids = []
        else:
            ids = self._track_set.ids()
            if self._filter_ids is not None:
                ids = [tid for tid in ids if tid in self._filter_ids]
            self._ids = ids
        self._apply_sort()
        self.endResetModel()

    def track_id_at(self, row: int) -> int | None:
        if 0 <= row < len(self._ids):
            return self._ids[row]
        return None

    def row_for_track_id(self, track_id: int) -> int:
        try:
            return self._ids.index(int(track_id))
        except ValueError:
            return -1

    def _apply_sort(self) -> None:
        if not self._ids or self._track_set is None:
            return
        col = self._sort_column
        reverse = self._sort_order == Qt.SortOrder.DescendingOrder
        if col == 0:
            self._ids.sort(reverse=reverse)
            return
        def key(tid: int):
            track = self._track_set.get(tid) if self._track_set is not None else None
            if track is None:
                return (0, tid)
            if col == 1:
                return (len(track), tid)
            if col == 2:
                return (int(track.frames[0]) if len(track) else 0, tid)
            if col == 3:
                return (int(track.frames[-1]) if len(track) else 0, tid)
            if col == 4:
                manual = bool(any(int(v) == 1 for v in track.sources.tolist()))
                return (int(manual), tid)
            if col == 5:
                summary = self._metrics.summaries.get(tid) if self._metrics else None
                speed = summary.mean_speed if summary is not None else float("-inf")
                if speed != speed:
                    speed = float("-inf")
                return (speed, tid)
            return (tid,)
        self._ids.sort(key=key, reverse=reverse)

    def sort(self, column: int, order: Qt.SortOrder = Qt.SortOrder.AscendingOrder) -> None:
        if column < 0 or column >= len(self.HEADERS):
            return
        old_ids = list(self._ids)
        self.layoutAboutToBeChanged.emit()
        self._sort_column = int(column)
        self._sort_order = order
        self._apply_sort()
        new_rows = {tid: row for row, tid in enumerate(self._ids)}
        persistent = self.persistentIndexList()
        new_indexes = [
            self.index(new_rows.get(old_ids[index.row()], index.row()), index.column())
            if 0 <= index.row() < len(old_ids)
            else index
            for index in persistent
        ]
        self.changePersistentIndexList(persistent, new_indexes)
        self.layoutChanged.emit()

    def rowCount(self, parent=None) -> int:
        if parent is not None and parent.isValid():
            return 0
        return len(self._ids)

    def columnCount(self, parent=None) -> int:
        return len(self.HEADERS)

    def headerData(self, section, orientation, role=None):
        if orientation == Qt.Orientation.Horizontal:
            if role == Qt.ItemDataRole.DisplayRole:
                if 0 <= section < len(self.HEADERS):
                    return self.HEADERS[section]
            if role == Qt.ItemDataRole.TextAlignmentRole:
                return int(Qt.AlignmentFlag.AlignCenter)
        return None

    def data(self, index: QModelIndex, role=None):
        if not index.isValid() or index.row() >= len(self._ids) or self._track_set is None:
            return None
        tid = self._ids[index.row()]
        track = self._track_set.get(tid)
        if track is None:
            return None
        col = index.column()
        if role in (None, Qt.ItemDataRole.DisplayRole):
            if col == 0:
                return tid
            if col == 1:
                return len(track)
            if col == 2:
                return int(track.frames[0]) + 1 if len(track) else None
            if col == 3:
                return int(track.frames[-1]) + 1 if len(track) else None
            if col == 4:
                return "是" if any(int(v) == 1 for v in track.sources.tolist()) else ""
            if col == 5:
                if self._metrics is None:
                    return "—"
                summary = self._metrics.summaries.get(tid)
                if summary is None or summary.mean_speed != summary.mean_speed:
                    return "—"
                unit = self._metrics.units.speed
                return f"{summary.mean_speed:.3g} {unit}"
        if role == Qt.ItemDataRole.ForegroundRole:
            return self._color_for_track(tid)
        if role == Qt.ItemDataRole.TextAlignmentRole:
            if 0 <= col < len(self.HEADERS):
                return int(Qt.AlignmentFlag.AlignCenter)
        if role == Qt.ItemDataRole.UserRole:
            return tid
        return None
