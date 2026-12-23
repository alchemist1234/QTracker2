"""Particle list panel with filtering, multi-selection and context actions."""

from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QStyle,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from qtracker.core.util import split_indexes_text
from qtracker.ui.models import ParticleListModel


class _ParticleHeaderView(QHeaderView):
    """Header that ignores clicks on non-sortable columns."""

    def __init__(self, orientation, parent=None):
        super().__init__(orientation, parent)
        self._non_sortable: frozenset[int] = frozenset()

    def set_non_sortable_sections(self, sections) -> None:
        self._non_sortable = frozenset(int(s) for s in sections)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self.orientation() == Qt.Orientation.Horizontal:
            section = self.logicalIndexAt(event.position().toPoint())
            if section in self._non_sortable:
                event.ignore()
                return
        super().mousePressEvent(event)


class ParticleListPanel(QWidget):
    sig_selection_changed = Signal(object)
    sig_filter_changed = Signal(object)
    sig_context_action = Signal(str, object)
    sig_track_activated = Signal(int)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        top = QHBoxLayout()
        self.filter_edit = QLineEdit(self)
        self.filter_edit.setPlaceholderText(self.tr("筛选粒子，如 1-5 10,15"))
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_hint = QLabel("", self)
        self.filter_hint.setStyleSheet("color: #b26a00;")
        top.addWidget(self.filter_edit, 1)
        layout.addLayout(top)
        layout.addWidget(self.filter_hint)
        self.table_view = QTableView(self)
        self.model = ParticleListModel(self)
        header = _ParticleHeaderView(Qt.Orientation.Horizontal, self.table_view)
        header.setSectionsClickable(True)
        header.set_non_sortable_sections(self.model.NON_SORTABLE_COLUMNS)
        self.table_view.setHorizontalHeader(header)
        self.table_view.setModel(self.model)
        self.table_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table_view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table_view.setSortingEnabled(True)
        self.table_view.setWordWrap(False)
        self.table_view.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table_view.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table_view.verticalHeader().setVisible(False)
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setMinimumSectionSize(24)
        self.table_view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        layout.addWidget(self.table_view, 1)
        self.stats_label = QLabel(self.tr("显示 0 / 总 0 条轨迹"), self)
        layout.addWidget(self.stats_label)
        self._syncing_selection = False
        self._emitting_filter_signal = False
        self._selection: frozenset[int] = frozenset()
        self._ideal_column_widths: list[int] = []
        self.filter_edit.textChanged.connect(self._on_filter_text)
        self.table_view.selectionModel().selectionChanged.connect(self._on_view_selection)
        self.table_view.doubleClicked.connect(self._on_double_clicked)
        self.table_view.customContextMenuRequested.connect(self._show_context_menu)

    # ----- state setters -------------------------------------------------
    def _apply_model_change(self, change, *, fit_columns: bool = False) -> None:
        """Run a model reset while preserving the panel/controller selection."""
        previous = self._selection
        self._syncing_selection = True
        try:
            change()
            if fit_columns:
                self._fit_columns()
            self._apply_view_selection(previous)
        finally:
            self._syncing_selection = False

    def _fit_columns(self) -> None:
        """把列宽收紧到内容宽度，避免短文本占用大片空白。"""
        self.table_view.resizeColumnsToContents()
        self._ideal_column_widths = []
        for column in range(self.model.columnCount()):
            width = self.table_view.columnWidth(column)
            self._ideal_column_widths.append(max(28, min(width, 120)))
        if self.isVisible():
            self._apply_column_widths()
        else:
            for column, width in enumerate(self._ideal_column_widths):
                self.table_view.setColumnWidth(column, width)

    def _apply_column_widths(self) -> None:
        """Apply ideal widths, shrinking only as needed to fit the viewport."""
        columns = self.model.columnCount()
        if columns <= 0:
            return
        ideal = list(self._ideal_column_widths)
        if len(ideal) != columns:
            ideal = [self.table_view.columnWidth(column) for column in range(columns)]
        total = sum(ideal)
        viewport_width = self.table_view.viewport().width()
        min_section = max(24, self.table_view.horizontalHeader().minimumSectionSize())
        if viewport_width <= 0 or total <= viewport_width:
            new_widths = ideal
        else:
            available = max(min_section * columns, viewport_width)
            scale = available / float(total)
            new_widths = [max(min_section, int(width * scale)) for width in ideal]
            while sum(new_widths) > available:
                widest = max(range(columns), key=lambda col: new_widths[col])
                if new_widths[widest] <= min_section:
                    break
                new_widths[widest] -= 1
        for column, width in enumerate(new_widths):
            if self.table_view.columnWidth(column) != width:
                self.table_view.setColumnWidth(column, width)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._apply_column_widths()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._apply_column_widths()

    def content_max_width(self) -> int:
        """Recommended sidebar width for 4-digit frame counts and xxxx-xxxx ranges."""
        view = self.table_view
        header = view.horizontalHeader()
        cell_metrics = view.fontMetrics()
        samples = ("9999", "9999", "9999-9999")
        columns_total = 0
        for index, sample in enumerate(samples):
            header_width = header.sectionSizeHint(index)
            cell_width = cell_metrics.horizontalAdvance(sample) + 8
            columns_total += max(28, header_width, cell_width)
        scrollbar = self.style().pixelMetric(
            QStyle.PixelMetric.PM_ScrollBarExtent, None, view.verticalScrollBar()
        )
        margins = self.layout().contentsMargins()
        frame = view.frameWidth() * 2
        # Extra 4px keeps the last column clear of the scrollbar edge at high DPI.
        return int(columns_total + margins.left() + margins.right() + frame + scrollbar + 4)

    def _apply_view_selection(self, selection: frozenset[int]) -> None:
        selection_model = self.table_view.selectionModel()
        if selection_model is None:
            return
        from PySide6.QtCore import QItemSelectionModel
        selection_model.clearSelection()
        for tid in selection:
            row = self.model.row_for_track_id(tid)
            if row >= 0:
                index = self.model.index(row, 0)
                selection_model.select(
                    index,
                    QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
                )

    def set_track_set(self, track_set, metrics=None) -> None:
        self._apply_model_change(
            lambda: self.model.set_track_set(
                track_set, filter_ids=self._current_filter(), metrics=metrics
            ),
            fit_columns=True,
        )
        self._update_stats()

    def set_metrics(self, metrics) -> None:
        self._apply_model_change(lambda: self.model.set_metrics(metrics), fit_columns=True)
        self._update_stats()

    def set_particle_colors(self, colors) -> None:
        self.model.set_particle_colors(colors)

    def set_selection(self, ids) -> None:
        new_selection = frozenset(int(i) for i in (ids or ()))
        self._selection = new_selection
        self._syncing_selection = True
        try:
            self._apply_view_selection(new_selection)
        finally:
            self._syncing_selection = False

    def selected_ids(self) -> frozenset[int]:
        rows = {idx.row() for idx in self.table_view.selectionModel().selectedRows()}
        ids = set()
        for row in rows:
            tid = self.model.track_id_at(row)
            if tid is not None:
                ids.add(tid)
        return frozenset(ids)

    def set_filter_ids(self, ids) -> None:
        if ids is None:
            self._apply_model_change(lambda: self.model.set_filter_ids(None))
        else:
            values = frozenset(int(i) for i in ids)
            self._apply_model_change(lambda: self.model.set_filter_ids(values or None))
        self._update_stats()

    def _current_filter(self):
        text = self.filter_edit.text().strip()
        if not text:
            return None
        ids = split_indexes_text(text)
        return ids or None

    def _update_stats(self) -> None:
        total = 0
        if self.model.track_set is not None:
            total = len(self.model.track_set.ids())
        shown = self.model.rowCount()
        self.stats_label.setText(self.tr("显示 {shown} / 总 {total} 条轨迹").format(shown=shown, total=total))

    # ----- slots ---------------------------------------------------------
    def _emit_filter_change(self, ids) -> None:
        self._emitting_filter_signal = True
        try:
            self.sig_filter_changed.emit(ids)
        finally:
            self._emitting_filter_signal = False

    def _on_filter_text(self, text: str) -> None:
        stripped = text.strip()
        if not stripped:
            self.filter_hint.setText("")
            self._apply_model_change(lambda: self.model.set_filter_ids(None))
            self._emit_filter_change(None)
        else:
            ids = split_indexes_text(stripped)
            if not ids:
                self.filter_hint.setText(self.tr("未识别到编号，已显示全部"))
                self._apply_model_change(lambda: self.model.set_filter_ids(None))
                self._emit_filter_change(None)
            else:
                self.filter_hint.setText("")
                self._apply_model_change(lambda: self.model.set_filter_ids(ids))
                self._emit_filter_change(frozenset(ids))
        self._update_stats()

    def _on_view_selection(self, *_args) -> None:
        if self._syncing_selection:
            return
        ids = self.selected_ids()
        if ids != self._selection:
            self._selection = ids
            self.sig_selection_changed.emit(ids)

    def _on_double_clicked(self, index) -> None:
        tid = self.model.track_id_at(index.row()) if index.isValid() else None
        if tid is not None:
            self.sig_track_activated.emit(int(tid))

    def _show_context_menu(self, pos: QPoint) -> None:
        index = self.table_view.indexAt(pos)
        tid = self.model.track_id_at(index.row()) if index.isValid() else None
        ids = self.selected_ids()
        if tid is not None and tid not in ids:
            ids = frozenset({tid})
        payload = {"selection": ids, "track_id": tid, "source": "particle_list"}
        menu = QMenu(self)
        def add(label, name, enabled=True):
            action = menu.addAction(label)
            action.setEnabled(enabled)
            action.triggered.connect(lambda _=False, n=name: self.sig_context_action.emit(n, payload))
            return action
        add(self.tr("删除轨迹"), "delete_tracks", bool(ids))
        add(self.tr("合并所选粒子"), "merge_selected", len(ids) >= 2)
        add(self.tr("重命名/改编号"), "relabel_track", bool(ids))
        add(self.tr("缩放到所选"), "zoom_to_selection", bool(ids))
        menu.popup(self.table_view.viewport().mapToGlobal(pos))
