"""Qt table models for analysis results (migrated from legacy qt_models)."""

from __future__ import annotations

from typing import List

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt

from src.model.models import AnalyzeResult


class AnalyzeResultModel(QAbstractTableModel):
    """Table model displaying per-observation metrics of one particle."""

    def __init__(self, data: List[AnalyzeResult] | None = None):
        super().__init__()
        self._data: List[AnalyzeResult] = [] if data is None else list(data)
        self.headers = ["帧", "时间", "x(px)", "y(px)", "x(μm)", "y(μm)", "距离", "速度", "角度"]

    def rowCount(self, parent=None):
        return len(self._data)

    def columnCount(self, parent=None):
        return len(self.headers)

    def data(self, index: QModelIndex, role=None):
        if role in (None, Qt.ItemDataRole.DisplayRole) and 0 <= index.row() < len(self._data):
            return self._data[index.row()].data(index.column())
        return None

    def headerData(self, section, orientation, role=None):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.headers[section]
        return None

    def reset_data(self, data: List[AnalyzeResult]):
        self.beginResetModel()
        self._data = list(data)
        self.endResetModel()
