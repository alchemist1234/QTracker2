from fractions import Fraction

import numpy as np
from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtGui import QCloseEvent, QShowEvent
from PySide6.QtWidgets import QCompleter, QDialog, QFileDialog, QInputDialog

from qtracker.core.analysis import compute_metrics
from qtracker.core.models import VideoMeta
from qtracker.core.timebase import TimeBase
from qtracker.core.util import split_indexes_text
from qtracker.ui.models import AnalyzeResultModel
from src.model.models import AnalyzeResult
from src.ui.analyze_result_ui import Ui_dialog_result
from src.util.csv_export import write_csv_rows


class ResultDialog(QDialog):
    """Particle motion result window backed by core metrics via TrackController."""

    sig_closed = Signal()

    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.ui = Ui_dialog_result()
        self.ui.setupUi(self)
        self.setModal(False)
        self.controller = controller
        self._rows_by_id: dict[int, list[AnalyzeResult]] = {}
        self._metrics_cache_key = None
        self._metrics_cache = None
        self.ui.cb_particle.currentIndexChanged.connect(self.change_result)
        self.ui.btn_export.clicked.connect(self.export)
        self.ui.btn_close.clicked.connect(self.close)
        try:
            self.controller.sig_tracks_changed.connect(self._on_controller_changed)
            self.controller.sig_display_changed.connect(self._on_controller_changed)
        except Exception:
            pass

    def _on_controller_changed(self) -> None:
        if self.isVisible():
            self.reload()

    def _effective_timebase(self) -> TimeBase:
        tb = getattr(self.controller, "timebase", None)
        if isinstance(tb, TimeBase) and tb.fps > 0:
            return tb
        meta = getattr(self.controller, "meta", None)
        if isinstance(meta, VideoMeta) and meta.fps > 0:
            return TimeBase(meta)
        calibration = getattr(self.controller, "calibration", None)
        fps_override = getattr(calibration, "fps_override", None)
        if fps_override:
            return TimeBase(
                VideoMeta(width=1, height=1, fps=Fraction(fps_override), frame_count=None)
            )
        return TimeBase(VideoMeta(width=1, height=1, fps=Fraction(1, 1), frame_count=None))

    def _compute_rows(self) -> dict[int, list[AnalyzeResult]]:
        controller = self.controller
        track_set = controller.track_set
        calibration = controller.calibration
        timebase = self._effective_timebase()
        try:
            key = (
                id(track_set),
                track_set.revision,
                calibration,
                timebase.fps,
                timebase.is_vfr,
                id(timebase.index),
            )
        except Exception:
            key = None
        if key is not None and key == self._metrics_cache_key and self._metrics_cache is not None:
            return self._metrics_cache
        metrics = compute_metrics(track_set, timebase, calibration)
        grouped: dict[int, list[AnalyzeResult]] = {tid: [] for tid in track_set.ids()}
        n = len(metrics.obs_track_id)
        for i in range(n):
            track_id = int(metrics.obs_track_id[i])
            row = AnalyzeResult(int(metrics.obs_frame[i]) + 1, track_id)
            dt = float(metrics.obs_dt_s[i])
            row.duration = dt if np.isfinite(dt) else 0.0
            row.x_px = float(metrics.obs_x_px[i])
            row.y_px = float(metrics.obs_y_px[i])
            row.x_micro = float(metrics.obs_x[i])
            row.y_micro = float(metrics.obs_y[i])
            distance = float(metrics.obs_distance[i])
            row.distance = distance if np.isfinite(distance) else 0.0
            angle = float(metrics.obs_angle_deg[i])
            row.angle = angle if np.isfinite(angle) else 0.0
            grouped.setdefault(track_id, []).append(row)
        for tid in list(grouped):
            grouped[tid].sort(key=lambda r: r.frame)
        self._metrics_cache_key = key
        self._metrics_cache = grouped
        self._rows_by_id = grouped
        return grouped

    def get_all_particle_ids(self) -> list[int]:
        try:
            return sorted(self.controller.track_set.ids())
        except Exception:
            return []

    def get_analyze_result_model(self, particle_id: int) -> AnalyzeResultModel:
        rows = self._compute_rows().get(int(particle_id), [])
        return AnalyzeResultModel(rows)

    def reload(self) -> None:
        current = self.ui.cb_particle.currentText()
        ids = self.get_all_particle_ids()
        self.ui.cb_particle.blockSignals(True)
        self.ui.cb_particle.clear()
        if ids:
            self.ui.cb_particle.addItems([str(i) for i in ids])
            completer = QCompleter(self.ui.cb_particle.model(), self)
            completer.setFilterMode(Qt.MatchFlag.MatchContains)
            self.ui.cb_particle.setCompleter(completer)
            index = 0
            if current.isdigit() and int(current) in ids:
                index = ids.index(int(current))
            self.ui.cb_particle.setCurrentIndex(index)
        self.ui.cb_particle.blockSignals(False)
        if ids:
            self.change_result(self.ui.cb_particle.currentIndex())
        else:
            self.ui.tv_data.setModel(None)

    def showEvent(self, event: QShowEvent) -> None:
        self._metrics_cache = None
        self._metrics_cache_key = None
        self.reload()
        super().showEvent(event)

    def closeEvent(self, event: QCloseEvent) -> None:
        self.sig_closed.emit()
        super().closeEvent(event)

    @Slot(int)
    def change_result(self, model_index: int) -> None:
        item_str = self.ui.cb_particle.itemText(model_index)
        if not item_str.isdigit():
            return
        particle_id = int(item_str)
        model = self.get_analyze_result_model(particle_id)
        self.ui.tv_data.setModel(model)

    def export(self) -> None:
        text, ok = QInputDialog.getText(self, "请输入", "粒子ID")
        if not ok:
            return
        ids = self.get_all_particle_ids()
        text_ids = split_indexes_text(text)
        if len(text_ids) > 0:
            ids = sorted(text_ids)
        file_name, _ = QFileDialog.getSaveFileName(self, "Export Data", "", filter="CSV File(*.csv)")
        if file_name:
            def iter_rows():
                for particle_id in ids:
                    yield [f"粒子{particle_id}"]
                    model: AnalyzeResultModel = self.get_analyze_result_model(particle_id)
                    yield model.headers
                    for r in range(model.rowCount()):
                        row = []
                        for c in range(model.columnCount()):
                            index = model.createIndex(r, c)
                            cell = model.data(index, Qt.ItemDataRole.DisplayRole)
                            row.append(str(cell))
                        yield row
                    yield []

            write_csv_rows(file_name, iter_rows())
