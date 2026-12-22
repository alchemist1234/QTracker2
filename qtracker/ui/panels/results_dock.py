"""Results dock with detail table, summary cards/table and speed chart."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDockWidget,
    QHBoxLayout,
    QLabel,
    QLayout,
    QMainWindow,
    QPushButton,
    QTableView,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from qtracker.core.analysis.metrics import MetricsResult
from qtracker.ui.models import MetricsTableModel, TrackSummaryModel
from qtracker.ui.widgets.speed_chart import SpeedChartWidget


class HeightResizeHandle(QWidget):
    """Thin draggable grip at the top of the results dock for adjusting its height."""

    sig_drag_started = Signal()
    sig_drag_moved = Signal(int)
    sig_drag_finished = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("results_height_handle")
        self.setFixedHeight(9)
        self.setCursor(Qt.CursorShape.SizeVerCursor)
        self.setToolTip(self.tr("拖动调整结果面板高度"))
        self.setAccessibleName(self.tr("调整结果面板高度"))
        self._press_y: float | None = None
        self._hover = False

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_y = float(event.globalPosition().y())
            self.sig_drag_started.emit()
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._press_y is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            delta = int(round(float(event.globalPosition().y()) - self._press_y))
            self.sig_drag_moved.emit(delta)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._press_y is not None:
            self._press_y = None
            self.sig_drag_finished.emit()
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        try:
            palette = self.palette()
            divider = QColor(palette.color(QPalette.ColorRole.Mid))
            divider.setAlpha(110)
            painter.fillRect(0, 0, self.width(), 1, divider)
            role = (
                QPalette.ColorRole.Highlight
                if (self._hover or self._press_y is not None)
                else QPalette.ColorRole.Mid
            )
            color = QColor(palette.color(role))
            if self._press_y is None and not self._hover:
                color.setAlpha(170)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            cx = self.width() / 2.0
            cy = self.height() / 2.0 + 0.5
            painter.drawRoundedRect(QRectF(cx - 18.0, cy - 1.5, 36.0, 3.0), 1.5, 1.5)
        finally:
            painter.end()


class ResultsDock(QDockWidget):
    sig_export_requested = Signal(object)
    sig_track_activated = Signal(int)
    sig_scope_changed = Signal(object)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(self.tr("结果"), parent)
        self.setObjectName("results_dock")
        self._metrics: MetricsResult | None = None
        self._filter_ids: frozenset[int] | None = None
        self._selection: frozenset[int] = frozenset()
        self._scope_ids: tuple[int, ...] | None = None
        self._updating = False
        self._resize_start_height = 0

        content = QWidget(self)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(4, 0, 4, 4)
        layout.setSpacing(3)
        self.resize_handle = HeightResizeHandle(content)
        layout.addWidget(self.resize_handle)
        top = QHBoxLayout()
        self.scope_combo = QComboBox(content)
        self.scope_combo.addItem(self.tr("全部粒子"), "all")
        self.scope_combo.addItem(self.tr("当前筛选"), "filter")
        self.scope_combo.addItem(self.tr("选中的 0 个"), "selection")
        self.status_label = QLabel(self.tr("等待计算…"), content)
        self.units_note_label = QLabel("", content)
        self.calibration_button = QPushButton(self.tr("去校准"), content)
        self.export_button = QPushButton(self.tr("导出数据…"), content)
        top.addWidget(QLabel(self.tr("范围"), content))
        top.addWidget(self.scope_combo)
        top.addWidget(self.status_label, 1)
        top.addWidget(self.units_note_label)
        top.addWidget(self.calibration_button)
        top.addWidget(self.export_button)
        layout.addLayout(top)

        self.tabs = QTabWidget(content)
        # details
        self.details_model = MetricsTableModel(self)
        self.details_view = QTableView(self)
        self.details_view.setModel(self.details_model)
        self.details_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.details_view.verticalHeader().setVisible(False)
        self.tabs.addTab(self.details_view, self.tr("明细"))
        # summary
        summary_widget = QWidget(self)
        sl = QVBoxLayout(summary_widget)
        cards = QHBoxLayout()
        self.card_tracks = QLabel("0", summary_widget)
        self.card_observations = QLabel("0", summary_widget)
        self.card_duration = QLabel("0 s", summary_widget)
        self.card_mean_speed = QLabel("—", summary_widget)
        self.card_max_speed = QLabel("—", summary_widget)
        for title, label in (
            ("轨迹数", self.card_tracks),
            ("观测数", self.card_observations),
            ("平均时长", self.card_duration),
            ("平均速度", self.card_mean_speed),
            ("最大速度", self.card_max_speed),
        ):
            box = QWidget(summary_widget)
            bl = QVBoxLayout(box)
            bl.setContentsMargins(4, 2, 4, 2)
            t = QLabel(title, box)
            t.setStyleSheet("color: gray;")
            label.setStyleSheet("font-weight: bold;")
            bl.addWidget(t)
            bl.addWidget(label)
            cards.addWidget(box)
        sl.addLayout(cards)
        self.summary_model = TrackSummaryModel(self)
        self.summary_view = QTableView(summary_widget)
        self.summary_view.setModel(self.summary_model)
        self.summary_view.setSortingEnabled(True)
        self.summary_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.summary_view.verticalHeader().setVisible(False)
        sl.addWidget(self.summary_view, 1)
        self.tabs.addTab(summary_widget, self.tr("汇总"))
        self.summary_page = summary_widget
        # chart
        self.chart_widget = SpeedChartWidget(self)
        self.tabs.addTab(self.chart_widget, self.tr("图表"))
        layout.addWidget(self.tabs, 1)
        self.setWidget(content)

        # Keep the dock compactable so the user can shrink or expand it freely.
        self.details_view.setMinimumHeight(40)
        self.summary_view.setMinimumHeight(40)
        self.summary_page.setMinimumHeight(40)
        self.chart_widget.setMinimumHeight(40)
        self.tabs.setMinimumHeight(60)
        content.setMinimumHeight(72)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.setMinimumHeight(110)

        self.resize_handle.sig_drag_started.connect(self._on_height_drag_started)
        self.resize_handle.sig_drag_moved.connect(self._on_height_drag_moved)
        self.resize_handle.sig_drag_finished.connect(self._on_height_drag_finished)
        self.scope_combo.currentIndexChanged.connect(self._on_scope_changed)
        self.export_button.clicked.connect(self._on_export_clicked)
        self.details_view.doubleClicked.connect(self._on_details_double_clicked)
        self.summary_view.doubleClicked.connect(self._on_summary_double_clicked)
        self._update_scope_controls()

    @property
    def metrics(self) -> MetricsResult | None:
        return self._metrics

    # ----- height resize handle ------------------------------------------
    def _on_height_drag_started(self) -> None:
        self._resize_start_height = int(self.height())

    def _on_height_drag_moved(self, delta_y: int) -> None:
        if self._resize_start_height <= 0:
            return
        # Dragging upward (negative delta) increases the dock height.
        target = max(int(self.minimumHeight()), int(self._resize_start_height - int(delta_y)))
        window = self.window()
        if isinstance(window, QMainWindow):
            try:
                window.resizeDocks([self], [target], Qt.Orientation.Vertical)
                return
            except Exception:
                pass
        self.resize(self.width(), target)

    def _on_height_drag_finished(self) -> None:
        self._resize_start_height = 0

    def set_metrics(self, metrics: MetricsResult | None) -> None:
        self._metrics = metrics
        self.details_model.set_metrics(metrics)
        self.summary_model.set_metrics(metrics)
        self.details_view.resizeColumnsToContents()
        self._apply_scope()
        self._update_cards()
        self._update_units_note()
        self.status_label.setText(
            self.tr("指标已更新") if metrics is not None else self.tr("暂无轨迹数据")
        )

    def set_calculating(self, calculating: bool) -> None:
        if calculating:
            self.status_label.setText(self.tr("计算中…"))
        elif self.status_label.text() == self.tr("计算中…"):
            self.status_label.setText(
                self.tr("指标已更新") if self._metrics is not None else self.tr("暂无轨迹数据")
            )

    def set_stale(self, stale: bool) -> None:
        if stale:
            self.status_label.setText(self.tr("结果已过期"))

    def set_selection(self, ids) -> None:
        self._selection = frozenset(int(i) for i in (ids or ()))
        self._update_scope_controls()
        if self.current_scope() == "selection":
            self._apply_scope()

    def set_filter_ids(self, ids) -> None:
        self._filter_ids = None if ids is None else frozenset(int(i) for i in ids)
        self._update_scope_controls()
        if self.current_scope() == "filter":
            self._apply_scope()

    def set_calibration_state(self, calibrated: bool) -> None:
        self._update_units_note(calibrated=bool(calibrated))
        self._update_cards()

    def current_scope(self) -> str:
        return str(self.scope_combo.currentData() or "all")

    def selected_scope_ids(self) -> tuple[int, ...] | None:
        scope = self.current_scope()
        if scope == "all":
            return None
        if scope == "filter":
            return tuple(sorted(self._filter_ids)) if self._filter_ids else None
        if scope == "selection":
            return tuple(sorted(self._selection))
        return None

    def _update_scope_controls(self) -> None:
        self._updating = True
        try:
            sel_item = 2
            self.scope_combo.setItemText(sel_item, self.tr("选中的 {n} 个").format(n=len(self._selection)))
            self.scope_combo.model().item(sel_item).setEnabled(bool(self._selection))
            self.scope_combo.model().item(1).setEnabled(bool(self._filter_ids))
        finally:
            self._updating = False

    def _on_scope_changed(self, _index: int) -> None:
        if self._updating:
            return
        self._apply_scope()
        self.sig_scope_changed.emit(self.selected_scope_ids())

    def _apply_scope(self) -> None:
        ids = self.selected_scope_ids()
        self._scope_ids = ids
        scope_set = None if ids is None else frozenset(ids)
        self.details_model.set_scope(scope_set)
        self.summary_model.set_scope(scope_set)
        chart_ids = None if ids is None else list(ids)
        if chart_ids is None and self._metrics is not None:
            chart_ids = sorted(self._metrics.summaries.keys())
        elif chart_ids is None:
            chart_ids = []
        self.chart_widget.set_metrics(self._metrics, chart_ids)
        self._update_cards()

    def _scoped_summaries(self):
        if self._metrics is None:
            return []
        ids = self.selected_scope_ids()
        if ids is None:
            return list(self._metrics.summaries.values())
        return [self._metrics.summaries[tid] for tid in ids if tid in self._metrics.summaries]

    def _update_cards(self) -> None:
        summaries = self._scoped_summaries()
        self.card_tracks.setText(str(len(summaries)))
        total_obs = sum(s.n_obs for s in summaries)
        self.card_observations.setText(str(total_obs))
        if summaries:
            avg_dur = sum(s.duration_s for s in summaries) / len(summaries)
            self.card_duration.setText(f"{avg_dur:.3g} s")
            speeds = [s.mean_speed for s in summaries if s.mean_speed == s.mean_speed]
            max_speeds = [s.max_speed for s in summaries if s.max_speed == s.max_speed]
            unit = self._metrics.units.speed if self._metrics else "px/s"
            self.card_mean_speed.setText(
                f"{sum(speeds)/len(speeds):.3g} {unit}" if speeds else "—"
            )
            self.card_max_speed.setText(
                f"{max(max_speeds):.3g} {unit}" if max_speeds else "—"
            )
        else:
            self.card_duration.setText("0 s")
            self.card_mean_speed.setText("—")
            self.card_max_speed.setText("—")

    def _update_units_note(self, *, calibrated: bool | None = None) -> None:
        if calibrated is None:
            if self._metrics is None:
                self.units_note_label.setText("")
                self.calibration_button.setVisible(False)
                return
            calibrated = self._metrics.px_per_um is not None
        self.units_note_label.setText(
            "" if calibrated else self.tr("未设置比例尺，结果以像素为单位")
        )
        self.calibration_button.setVisible(not calibrated)

    def _on_export_clicked(self) -> None:
        self.sig_export_requested.emit(self.selected_scope_ids())

    def _on_details_double_clicked(self, index) -> None:
        if not index.isValid():
            return
        tid = self.details_model.data(index, Qt.ItemDataRole.UserRole)
        if tid is not None:
            self.sig_track_activated.emit(int(tid))

    def _on_summary_double_clicked(self, index) -> None:
        if not index.isValid():
            return
        s = self.summary_model.summary_at(index.row())
        if s is not None:
            self.sig_track_activated.emit(int(s.track_id))
