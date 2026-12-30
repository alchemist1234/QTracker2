"""Self-painted speed-vs-time line chart."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QWidget

from qtracker.core.analysis.metrics import MetricsResult


class SpeedChartWidget(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setMinimumSize(240, 160)
        self._metrics: MetricsResult | None = None
        self._ids: list[int] = []
        self._colors: list[str] = ["#00FF00"]
        self._max_tracks = 20

    def set_particle_colors(self, colors) -> None:
        self._colors = list(colors) if colors else ["#00FF00"]
        self.update()

    def set_metrics(self, metrics: MetricsResult | None, track_ids: list[int] | None = None) -> None:
        self._metrics = metrics
        if metrics is None:
            self._ids = []
        else:
            ids = [int(i) for i in (track_ids if track_ids is not None else metrics.summaries.keys())]
            ids = [tid for tid in ids if tid in metrics.summaries]
            self._ids = ids[: self._max_tracks]
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        try:
            painter.fillRect(self.rect(), QColor(28, 28, 30))
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            metrics = self._metrics
            if metrics is None or not self._ids:
                painter.setPen(QColor(170, 170, 170))
                painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.tr("暂无速度数据"))
                return
            # gather series
            series = []
            for tid in self._ids:
                mask = metrics.obs_track_id == tid
                times = metrics.obs_time_s[mask]
                speeds = metrics.obs_speed[mask]
                pts = [(float(t), float(s)) for t, s in zip(times, speeds, strict=False) if s == s]
                if pts:
                    series.append((tid, pts))
            if not series:
                painter.setPen(QColor(170, 170, 170))
                painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.tr("暂无速度数据"))
                return
            margin_l, margin_r, margin_t, margin_b = 54.0, 14.0, 18.0, 30.0
            plot = QRectF(
                margin_l,
                margin_t,
                max(10.0, self.width() - margin_l - margin_r),
                max(10.0, self.height() - margin_t - margin_b),
            )
            all_t = [p[0] for _, pts in series for p in pts]
            all_v = [p[1] for _, pts in series for p in pts]
            t_min, t_max = min(all_t), max(all_t)
            if t_max <= t_min:
                t_max = t_min + 1.0
            v_min, v_max = min(all_v), max(all_v)
            if v_max <= v_min:
                v_max = v_min + 1.0
            painter.setPen(QPen(QColor(70, 70, 74), 1.0))
            for i in range(5):
                y = plot.top() + plot.height() * i / 4.0
                painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            axis_pen = QPen(QColor(180, 180, 185), 1.0)
            painter.setPen(axis_pen)
            painter.drawRect(plot)
            font = QFont(self.font())
            font.setPointSize(8)
            painter.setFont(font)
            painter.drawText(QRectF(4, plot.top() - 8, margin_l - 8, 16), Qt.AlignmentFlag.AlignRight, f"{v_max:.3g}")
            painter.drawText(
                QRectF(4, plot.bottom() - 8, margin_l - 8, 16), Qt.AlignmentFlag.AlignRight, f"{v_min:.3g}"
            )
            painter.drawText(
                QRectF(plot.left(), plot.bottom() + 4, plot.width(), 18),
                Qt.AlignmentFlag.AlignCenter,
                self.tr("时间 (s)"),
            )
            painter.save()
            painter.translate(14, plot.center().y())
            painter.rotate(-90)
            painter.drawText(
                QRectF(-plot.height() / 2, -10, plot.height(), 18), Qt.AlignmentFlag.AlignCenter, metrics.units.speed
            )
            painter.restore()
            for tid, pts in series:
                color = QColor(self._colors[(tid - 1) % len(self._colors)])
                painter.setPen(QPen(color, 1.6))
                prev_ok = False
                prev_point = None
                for t, speed in pts:
                    x = plot.left() + (t - t_min) / (t_max - t_min) * plot.width()
                    y = plot.bottom() - (speed - v_min) / (v_max - v_min) * plot.height()
                    point = QPointF(x, y)
                    if prev_ok and prev_point is not None:
                        painter.drawLine(prev_point, point)
                    prev_point = point
                    prev_ok = True
            # legend
            if len(series) >= 1:
                text = f"#{series[0][0]}"
                if len(self._ids) > 1:
                    text += " … " + self.tr("({n} 条)").format(n=len(self._ids))
                painter.setPen(QColor(200, 200, 200))
                painter.drawText(QRectF(plot.left(), 2, plot.width(), 16), Qt.AlignmentFlag.AlignRight, text)
        finally:
            painter.end()
