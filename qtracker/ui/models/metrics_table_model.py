"""Virtualized metrics detail table model reading MetricsResult arrays directly."""

from __future__ import annotations

from collections.abc import Iterable

import numpy as np
from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt

from qtracker.core.analysis.metrics import MetricsResult


class MetricsTableModel(QAbstractTableModel):
    def __init__(self, parent=None, *, metrics: MetricsResult | None = None):
        parent_obj = parent
        data_metrics = metrics
        if isinstance(parent, MetricsResult):
            data_metrics = parent
            parent_obj = None
        super().__init__(parent_obj)
        self._metrics: MetricsResult | None = None
        self._rows = np.empty(0, dtype=np.int64)
        self._scope_ids: frozenset[int] | None = None
        if data_metrics is not None:
            self.set_metrics(data_metrics)

    @property
    def metrics(self) -> MetricsResult | None:
        return self._metrics

    def set_metrics(self, metrics: MetricsResult | None) -> None:
        self.beginResetModel()
        self._metrics = metrics
        self._rebuild_rows()
        self.endResetModel()

    def set_scope(self, ids: Iterable[int] | None) -> None:
        self.beginResetModel()
        if ids is None:
            self._scope_ids = None
        else:
            self._scope_ids = frozenset(int(i) for i in ids)
        self._rebuild_rows()
        self.endResetModel()

    def _rebuild_rows(self) -> None:
        if self._metrics is None:
            self._rows = np.empty(0, dtype=np.int64)
            return
        if self._scope_ids is None:
            self._rows = np.arange(len(self._metrics.obs_track_id), dtype=np.int64)
        else:
            if not self._scope_ids:
                self._rows = np.empty(0, dtype=np.int64)
                return
            mask = np.isin(self._metrics.obs_track_id, np.fromiter(self._scope_ids, dtype=np.int32))
            self._rows = np.flatnonzero(mask).astype(np.int64)

    def _headers(self) -> list[str]:
        m = self._metrics
        space = m.units.space if m else "um"
        speed = m.units.speed if m else "um/s"
        dist = m.units.distance if m else "um"
        return [
            self.tr("粒子 ID"),
            self.tr("帧"),
            self.tr("时间 (s)"),
            "x (px)",
            "y (px)",
            f"x ({space})",
            f"y ({space})",
            f"dx ({space})",
            f"dy ({space})",
            self.tr("距离 ({unit})").format(unit=dist),
            "Δt (s)",
            self.tr("速度 ({unit})").format(unit=speed),
            self.tr("角度 (°)"),
        ]

    def rowCount(self, parent=None) -> int:
        if parent is not None and parent.isValid():
            return 0
        return int(len(self._rows))

    def columnCount(self, parent=None) -> int:
        return 13

    def headerData(self, section, orientation, role=None):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            headers = self._headers()
            if 0 <= section < len(headers):
                return headers[section]
        return None

    def _value(self, row_index: int, col: int):
        m = self._metrics
        if m is None or row_index < 0 or row_index >= len(self._rows):
            return None
        i = int(self._rows[row_index])
        if col == 0:
            return int(m.obs_track_id[i])
        if col == 1:
            return int(m.obs_frame[i]) + 1
        if col == 2:
            return float(m.obs_time_s[i])
        if col == 3:
            return float(m.obs_x_px[i])
        if col == 4:
            return float(m.obs_y_px[i])
        if col == 5:
            return float(m.obs_x[i])
        if col == 6:
            return float(m.obs_y[i])
        if col == 7:
            return float(m.obs_dx[i]) if np.isfinite(m.obs_dx[i]) else None
        if col == 8:
            return float(m.obs_dy[i]) if np.isfinite(m.obs_dy[i]) else None
        if col == 9:
            return float(m.obs_distance[i]) if np.isfinite(m.obs_distance[i]) else None
        if col == 10:
            return float(m.obs_dt_s[i]) if np.isfinite(m.obs_dt_s[i]) else None
        if col == 11:
            return float(m.obs_speed[i]) if np.isfinite(m.obs_speed[i]) else None
        if col == 12:
            return float(m.obs_angle_deg[i]) if np.isfinite(m.obs_angle_deg[i]) else None
        return None

    def data(self, index: QModelIndex, role=None):
        if not index.isValid():
            return None
        if role in (None, Qt.ItemDataRole.DisplayRole):
            return self._value(index.row(), index.column())
        if role == Qt.ItemDataRole.UserRole:
            m = self._metrics
            if m is None:
                return None
            i = int(self._rows[index.row()])
            return int(m.obs_track_id[i])
        return None
