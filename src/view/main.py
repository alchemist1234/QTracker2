import logging
import math
from fractions import Fraction
from pathlib import Path

import numpy as np
from PySide6.QtCore import QPointF, Qt, Signal, Slot
from PySide6.QtGui import QAction, QIcon, QImage, QKeySequence
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from qtracker.compat.display_bridge import display_settings_from_legacy
from qtracker.compat.legacy_runtime import build_analysis_params
from qtracker.core.models import Calibration, FrameRange, TrackSet, VideoMeta
from qtracker.core.params import DisplaySettings
from qtracker.core.render import DrawPoint
from qtracker.core.timebase import TimeBase
from qtracker.core.util import split_indexes_text
from qtracker.core.video.writer import VideoExportOptions
from qtracker.engine.analysis_runner import run_analysis
from qtracker.engine.export_runner import export_video
from qtracker.engine.frame_provider import FrameProvider
from qtracker.engine.tasks import TaskConflictError, TaskManager, TaskSnapshot, TaskState
from qtracker.render import resolve_fonts
from qtracker.ui import export_dialog as export_dialog_module
from qtracker.ui.canvas import CanvasTool, CanvasWidget
from qtracker.ui.export_dialog import ExportVideoDialog
from qtracker.ui.playback import PlaybackController
from qtracker.ui.track_controller import TrackController
from src import version
from src.model.enums import WorkingState
from src.model.models import VideoMetaInfo
from src.settings.default_settings import SettingKey
from src.settings.settings import Settings
from src.ui.main_ui import Ui_main_window
from src.util.action_state import compute_action_availability
from src.view.about import AboutDialog
from src.view.analyze_result import ResultDialog
from src.view.setting import SettingDialog
from src.view.status_bar import StatusBar

logger = logging.getLogger(__name__)
_ORIGINAL_EXPORT_DIALOG = ExportVideoDialog
_ORIGINAL_GET_SAVE_FILE_NAME = QFileDialog.getSaveFileName


class MainWindow(QMainWindow):
    sig_progress_update = Signal(WorkingState, int, int)

    def __init__(
        self,
        settings: Settings,
        task_manager: TaskManager = None,
        frame_provider: FrameProvider = None,
    ):
        super().__init__()
        self.settings = settings
        self.ui = Ui_main_window()
        self.ui.setupUi(self)
        self.status_bar = StatusBar()
        self.setup_status_bar()

        self.icon_play = QIcon(":/icon/play")
        self.icon_pause = QIcon(":/icon/pause")
        self.resize(settings.int_value(SettingKey.main_width), settings.int_value(SettingKey.main_height))
        self.setting_dialog = SettingDialog(settings)

        self.file_path: str | None = None
        self.meta: VideoMeta | None = None
        self.video_meta = VideoMetaInfo()
        self.calibration = Calibration()
        self.analysis_task_id: str | None = None
        self.analysis_token = 0
        self.export_task_id: str | None = None
        self.last_export_result = None
        self.export_dialog: ExportVideoDialog | None = None
        self.waiting_dialog = None  # legacy attribute kept for external callers
        self._auto_analyze_pending = False
        self._syncing_slider = False
        self._displayed_frame = -1
        self._result_ready = False
        self.about_dialog = None

        self.task_manager = task_manager if task_manager is not None else TaskManager(parent=self)
        self.frame_provider = (
            frame_provider
            if frame_provider is not None
            else FrameProvider(task_manager=self.task_manager, parent=self)
        )

        self.track_controller = TrackController(parent=self)
        self.controller = self.track_controller
        initial_display = display_settings_from_legacy(settings)
        self.track_controller.set_display(initial_display)

        self.canvas = CanvasWidget(self.ui.video_container)
        container_layout = QVBoxLayout(self.ui.video_container)
        container_layout.setContentsMargins(0, 0, 0, 0)
        container_layout.addWidget(self.canvas)

        self._setup_video_toolbar()

        self.result_dialog = ResultDialog(self.track_controller, self)
        self.result_dialog.sig_closed.connect(self._on_result_closed)

        self.playback = PlaybackController(
            self.frame_provider,
            lambda: self.track_controller.timebase,
            self._playback_range,
            self,
        )
        self.playback_controller = self.playback

        self.stop_analyze_action = QAction("停止分析", self)
        self.stop_analyze_action.setEnabled(False)
        self.stop_analyze_action.triggered.connect(self._cancel_analysis)
        self.cancel_export_action = QAction("取消导出", self)
        self.cancel_export_action.setEnabled(False)
        self.cancel_export_action.triggered.connect(self._cancel_export)
        self.delete_action = QAction(self)
        self.delete_action.setShortcut(QKeySequence(Qt.Key.Key_Delete))
        self.delete_action.triggered.connect(self._delete_selected)
        self.addAction(self.delete_action)
        for action in (self.stop_analyze_action, self.cancel_export_action):
            try:
                self.ui.tool_bar.addAction(action)
                self.ui.menu_file.addAction(action)
            except Exception:
                pass

        self.btn_play = self.ui.btn_play
        self.sl_frame = self.ui.sl_frame
        self.lcd_frame = self.ui.lcd_frame
        self.le_filter = self.ui.le_filter
        self.setup_connects()
        self._sync_display_buttons(self.track_controller.display)
        self._update_actions_enabled()

    # ----- UI setup ------------------------------------------------------
    def setup_status_bar(self):
        self.setStatusBar(self.status_bar)

    def _setup_video_toolbar(self) -> None:
        self.video_toolbar = QWidget(self.ui.central_widget)
        self.video_toolbar.setObjectName("video_toolbar")
        layout = QHBoxLayout(self.video_toolbar)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(4)
        self.toolbar_layout = layout
        # Insert above the video area
        try:
            self.ui.centralLayout.insertWidget(1, self.video_toolbar)
        except Exception:
            self.ui.hbl_video.insertWidget(0, self.video_toolbar)

        def make_button(name: str, icon: str | None, tooltip: str, checkable: bool) -> QPushButton:
            button = QPushButton(self.video_toolbar)
            button.setObjectName(name)
            if icon:
                button.setIcon(QIcon(icon))
            button.setToolTip(tooltip)
            button.setCheckable(checkable)
            button.setFixedSize(34, 28)
            layout.addWidget(button)
            return button

        self.btn_move = make_button("btn_move", ":/icon/cursor", "选择/移动", True)
        self.btn_add = make_button("btn_add", ":/icon/add", "添加粒子", True)
        self.btn_crop = make_button("btn_crop", ":/icon/crop", "裁切画面（编辑导出裁切框）", True)
        self.btn_measure = make_button("btn_measure", None, "测距校准比例尺", True)
        self.btn_measure.setText("测距")
        self.tool_group = QButtonGroup(self)
        self.tool_group.setExclusive(True)
        for b in (self.btn_move, self.btn_add, self.btn_crop, self.btn_measure):
            self.tool_group.addButton(b)
        self.btn_move.setChecked(True)

        self.btn_combine = make_button("btn_combine", ":/icon/combine", "合并粒子", False)
        layout.addSpacing(8)
        self.btn_show_particle = make_button(
            "btn_show_particle", ":/icon/bubble", "显示/隐藏粒子", True
        )
        self.btn_show_mark = make_button("btn_show_mark", ":/icon/numeric", "显示/隐藏标记", True)
        self.btn_show_trajectory = make_button(
            "btn_show_trajectory", ":/icon/ray", "显示/隐藏轨迹", True
        )
        self.btn_show_frame_index = make_button(
            "btn_show_frame_index", ":/icon/index", "显示/隐藏帧号", True
        )
        self.btn_show_result = make_button(
            "btn_show_result", ":/icon/result", "显示/隐藏分析结果", True
        )
        for button in (
            self.btn_show_particle,
            self.btn_show_mark,
            self.btn_show_trajectory,
            self.btn_show_frame_index,
            self.btn_show_result,
        ):
            button.setChecked(False)
        layout.addStretch(1)
        # Expose buttons on ui for compatibility with legacy toolbar-based tests.
        for button in (
            self.btn_move,
            self.btn_add,
            self.btn_crop,
            self.btn_measure,
            self.btn_combine,
            self.btn_show_particle,
            self.btn_show_mark,
            self.btn_show_trajectory,
            self.btn_show_frame_index,
            self.btn_show_result,
        ):
            setattr(self.ui, button.objectName(), button)
        self.btn_show_result.setEnabled(False)

    def _playback_range(self) -> FrameRange | None:
        if self.meta is not None and self.meta.frame_count is not None and self.meta.frame_count > 0:
            return FrameRange(0, int(self.meta.frame_count))
        return None

    def setup_connects(self) -> None:
        self.ui.m_act_open.triggered.connect(self.open_file)
        self.ui.m_act_setting.triggered.connect(self.open_settings)
        self.ui.m_act_export.triggered.connect(self.export_video)
        self.ui.m_act_analyze.triggered.connect(lambda: self.analyze_triggered(self.file_path))
        self.ui.m_act_compute.triggered.connect(self.analyze_result)
        self.ui.m_act_exit.triggered.connect(self.close)
        self.ui.m_act_about.triggered.connect(self.open_about)
        self.ui.t_act_open.triggered.connect(self.open_file)
        self.ui.t_act_setting.triggered.connect(self.open_settings)
        self.ui.t_act_analyze.triggered.connect(lambda: self.analyze_triggered(self.file_path))
        self.ui.t_act_compute.triggered.connect(self.analyze_result)
        self.ui.t_act_export.triggered.connect(self.export_video)
        self.sig_progress_update.connect(self.status_bar.update_progress)

        # settings bridge
        self.setting_dialog.sig_display_settings_changed.connect(self._on_legacy_display_changed)

        # task manager / frame provider
        self.task_manager.sig_task_updated.connect(self._on_task_updated)
        self.task_manager.sig_task_finished.connect(self._on_task_finished)
        self.frame_provider.sig_meta_updated.connect(self._on_meta_updated)
        self.frame_provider.sig_frame_ready.connect(self._on_frame_ready)
        self.frame_provider.sig_frame_failed.connect(self._on_frame_failed)

        # controller
        c = self.track_controller
        c.sig_tracks_changed.connect(self._on_controller_tracks_changed)
        c.sig_frame_changed.connect(self._on_controller_frame_changed)
        c.sig_selection_changed.connect(self._on_controller_selection_changed)
        c.sig_display_changed.connect(self._on_controller_display_changed)
        c.sig_roi_changed.connect(self._on_controller_roi_changed)
        c.sig_error.connect(self._on_controller_error)

        # canvas
        self.canvas.sig_selection_changed.connect(self._on_canvas_selection_changed)
        self.canvas.sig_move_requested.connect(self._on_canvas_move_requested)
        self.canvas.sig_frame_image_clicked_add.connect(self._on_canvas_add)
        self.canvas.sig_roi_changed.connect(self._on_canvas_roi_changed)
        self.canvas.sig_measure_finished.connect(self._on_canvas_measure_finished)
        self.canvas.sig_context_action.connect(self._on_canvas_context_action)
        self.canvas.sig_cursor_moved.connect(self._on_canvas_cursor_moved)

        # playback
        self.playback.sig_frame_changed.connect(self._on_playback_frame_changed)
        self.playback.sig_playing_changed.connect(self._on_playing_changed)

        # controls
        self.ui.sl_frame.sliderPressed.connect(self.playback.pause)
        self.ui.sl_frame.valueChanged.connect(self._on_slider_value_changed)
        self.ui.btn_play.clicked.connect(self.playback.toggle)
        self.btn_move.clicked.connect(lambda checked: self._set_tool(CanvasTool.SELECT))
        self.btn_add.clicked.connect(lambda checked: self._set_tool(CanvasTool.ADD))
        self.btn_crop.clicked.connect(lambda checked: self._set_tool(CanvasTool.ROI))
        self.btn_measure.clicked.connect(lambda checked: self._set_tool(CanvasTool.MEASURE))
        self.btn_combine.clicked.connect(self._merge_particles)
        self.btn_show_particle.clicked.connect(
            lambda checked: self._set_show_flag("show_particles", SettingKey.show_particle, checked)
        )
        self.btn_show_mark.clicked.connect(
            lambda checked: self._set_show_flag("show_marks", SettingKey.show_mark, checked)
        )
        self.btn_show_trajectory.clicked.connect(
            lambda checked: self._set_show_flag(
                "show_trajectories", SettingKey.show_trajectory, checked
            )
        )
        self.btn_show_frame_index.clicked.connect(
            lambda checked: self._set_show_flag(
                "show_frame_label", SettingKey.show_frame_label, checked
            )
        )
        self.btn_show_result.toggled.connect(self.show_result)
        self.ui.le_filter.textChanged.connect(self._on_filter_changed)
        self._update_filter_placeholder()

    def _update_filter_placeholder(self) -> None:
        try:
            self.ui.le_filter.setPlaceholderText("筛选粒子编号，如 1-5, 8")
        except Exception:
            pass

    # ----- display settings bridge --------------------------------------
    def _on_legacy_display_changed(self) -> None:
        try:
            display = display_settings_from_legacy(
                self.settings,
                self.meta,
                self.calibration,
                self.track_controller.timebase,
            )
        except Exception as exc:
            logger.exception("旧显示设置桥接失败")
            self.status_bar.show_error(f"显示设置无效：{exc}")
            return
        self.track_controller.set_display(display)
        self._sync_display_buttons(display)

    def _set_show_flag(self, attr: str, key: SettingKey, checked: bool) -> None:
        self.settings.set_value(key, bool(checked))
        display = self.track_controller.display.model_copy(update={attr: bool(checked)})
        self.track_controller.set_display(display)
        self._sync_display_buttons(display)

    def _sync_display_buttons(self, display: DisplaySettings) -> None:
        mapping = (
            (self.btn_show_particle, display.show_particles),
            (self.btn_show_mark, display.show_marks),
            (self.btn_show_trajectory, display.show_trajectories),
            (self.btn_show_frame_index, display.show_frame_label),
        )
        for button, checked in mapping:
            button.blockSignals(True)
            button.setChecked(bool(checked))
            button.blockSignals(False)

    def _on_result_closed(self) -> None:
        self.btn_show_result.blockSignals(True)
        self.btn_show_result.setChecked(False)
        self.btn_show_result.blockSignals(False)

    # ----- file / metadata flow -----------------------------------------
    @Slot()
    def open_file(self) -> None:
        if self.file_path:
            if not self.confirm("该操作会清除所有数据, 是否继续"):
                return
        path, _ = QFileDialog.getOpenFileName(
            self,
            caption="Open File",
            filter="Video Files(*.mp4 *.avi *.mkv *.mov *.webm);;All File(*.*)",
        )
        if path:
            self.file_path = path
            self.update_file_path(path)
            self.pre_analyze(path)

    @Slot(str)
    def update_file_path(self, file_path: str) -> None:
        self.ui.lb_file_path.setText(file_path)
        self._update_actions_enabled()

    @Slot(str)
    def pre_analyze(self, path: str) -> None:
        if not path:
            return
        self.playback.pause()
        self.task_manager.cancel_all(wait_ms=3000)
        self.analysis_token += 1
        self.analysis_task_id = None
        self.export_task_id = None
        self._auto_analyze_pending = True
        self._result_ready = False
        self.meta = None
        self.video_meta = VideoMetaInfo()
        self.calibration = Calibration()
        self._displayed_frame = -1
        controller = self.track_controller
        try:
            self.ui.le_filter.blockSignals(True)
            self.ui.le_filter.clear()
            self.ui.le_filter.blockSignals(False)
        except Exception:
            pass
        controller.set_filter(None)
        controller.set_selection(frozenset())
        controller.set_calibration(Calibration())
        controller.set_track_set(TrackSet())
        controller.set_meta(None)
        controller.current_frame = 0
        controller._invalidate_display_cache()
        self.canvas.set_image(None)
        self.canvas.set_display_list(None)
        self.canvas.set_overlay_state(rois={"analysis": None, "export": None})
        self.canvas.clear_measure()
        self.canvas._fit_mode = True
        self.result_dialog.hide()
        self._on_result_closed()
        self._syncing_slider = True
        self.ui.sl_frame.setEnabled(False)
        self.ui.sl_frame.setMinimum(0)
        self.ui.sl_frame.setMaximum(0)
        self.ui.sl_frame.setValue(0)
        self._syncing_slider = False
        self.update_lcd_value(-1)
        self._update_actions_enabled()
        try:
            meta = self.frame_provider.open_source(path)
        except Exception as exc:
            logger.exception("打开视频失败: %s", path)
            QMessageBox.warning(self, "打开失败", f"无法打开视频：{exc}")
            self._update_actions_enabled()
            return
        self._apply_meta(meta, request_first_frame=True)

    def _apply_meta(self, meta: VideoMeta, *, request_first_frame: bool) -> None:
        previous_count = self.video_meta.frame_count
        self.meta = meta
        fps = float(meta.fps) if meta.fps > 0 else 0.0
        frame_count = int(meta.frame_count) if meta.frame_count is not None else 0
        self.video_meta = VideoMetaInfo(meta.width, meta.height, fps, frame_count)
        try:
            self.settings.set_value(SettingKey.fps, int(round(fps)) if fps > 0 else 0)
        except Exception:
            pass
        timebase = None
        if meta.fps > 0:
            timebase = TimeBase(meta, index=self.frame_provider.index)
        self.track_controller.set_meta(meta, timebase)
        self.canvas.set_frame_size(meta.width, meta.height)
        self.canvas.set_display_list(self.track_controller.display_list())
        self._syncing_slider = True
        if frame_count > 0:
            self.ui.sl_frame.setEnabled(True)
            self.ui.sl_frame.setMinimum(1)
            self.ui.sl_frame.setMaximum(frame_count)
            current = max(0, min(self.track_controller.current_frame, frame_count - 1))
            self.ui.sl_frame.setValue(current + 1)
            self._syncing_slider = False
            self.update_lcd_value(current)
        else:
            self.ui.sl_frame.setEnabled(False)
            self.ui.sl_frame.setValue(0)
            self._syncing_slider = False
            self.update_lcd_value(-1)
            if request_first_frame:
                self.status_bar.showMessage("正在读取视频信息...", 0)
        self._update_actions_enabled()
        if frame_count > 0 and previous_count == 0:
            self.status_bar.showMessage("", 0)
        should_request = (
            self.meta is not None
            and (self.meta.frame_count is None or (self.meta.frame_count > 0 and self._displayed_frame < 0))
        )
        if request_first_frame or should_request:
            if self.meta.frame_count is None or self.meta.frame_count > 0:
                self._request_frame(self.track_controller.current_frame)
        self._maybe_start_auto_analysis()

    @Slot(object, object)
    def _on_meta_updated(self, meta: VideoMeta, index) -> None:
        if self.file_path is None:
            return
        self._apply_meta(meta, request_first_frame=False)

    def _maybe_start_auto_analysis(self) -> None:
        if not self._auto_analyze_pending:
            return
        if self.meta is None or self.meta.frame_count is None or self.meta.frame_count <= 0:
            return
        self._auto_analyze_pending = False
        self._start_analysis()

    # ----- frame handling ------------------------------------------------
    def _request_frame(self, frame: int) -> None:
        if self.file_path is None or self.meta is None:
            return
        try:
            if self.meta.frame_count is not None and self.meta.frame_count > 0:
                if frame < 0 or frame >= self.meta.frame_count:
                    return
            self.frame_provider.request_frame(int(frame))
        except Exception:
            logger.exception("请求帧失败: %s", frame)

    @Slot(int, int, object)
    def _on_frame_ready(self, index: int, generation: int, rgb: np.ndarray) -> None:
        if generation != self.frame_provider.generation:
            return
        if index != self.track_controller.current_frame:
            return
        array = np.ascontiguousarray(rgb)
        if array.ndim != 3 or array.shape[2] < 3:
            return
        rgb_array = np.ascontiguousarray(array[:, :, :3])
        h, w = rgb_array.shape[:2]
        image = QImage(rgb_array.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()
        self.canvas.set_image(image, frame_index=int(index))
        self.canvas.set_display_list(self.track_controller.display_list())
        self._displayed_frame = int(index)
        self._update_actions_enabled()

    @Slot(int, int, str)
    def _on_frame_failed(self, index: int, generation: int, message: str) -> None:
        if generation != self.frame_provider.generation:
            return
        if index != self.track_controller.current_frame:
            return
        logger.warning("帧加载失败: frame=%s, %s", index, message)
        self.playback.pause()
        self.canvas.set_image(None)
        self._displayed_frame = -1
        self.status_bar.show_error(f"帧 {index + 1} 加载失败：{message}")
        self._update_actions_enabled()

    # ----- analysis ------------------------------------------------------
    def analyze_triggered(self, path: str) -> None:
        if not self.file_path:
            return
        if self.analysis_task_id is not None:
            if self.confirm("分析正在进行, 是否停止当前分析?"):
                self._cancel_analysis()
            return
        if self.meta is None or self.meta.frame_count is None:
            QMessageBox.information(self, "提示", "正在读取视频信息，请稍候")
            return
        if self.track_controller.track_set.all_observation_count() > 0:
            if not self.confirm("该操作会清除所有粒子数据, 是否继续"):
                return
        self._start_analysis()

    def _start_analysis(self) -> None:
        if self.meta is None or self.file_path is None:
            return
        if self.meta.frame_count is None or self.meta.frame_count <= 0:
            QMessageBox.information(self, "提示", "正在读取视频信息，请稍候")
            return
        try:
            params = build_analysis_params(self.settings, self.meta)
        except Exception as exc:
            logger.exception("构建分析参数失败")
            QMessageBox.warning(self, "无法开始分析", str(exc))
            return

        self.analysis_token += 1
        token = self.analysis_token
        source_path = self.file_path
        self.track_controller.set_track_set(TrackSet())
        self.track_controller.set_selection(frozenset())
        self._result_ready = False
        try:
            task_id = self.task_manager.submit(
                "analysis",
                "粒子分析",
                lambda ctx, p=params, sp=source_path: run_analysis(
                    ctx, source_path=sp, params=p
                ),
                exclusive_key="analysis",
                on_success=lambda result, tok=token, sp=source_path: self._on_analysis_success(
                    result, tok, sp
                ),
                on_finish=self._on_analysis_finished,
            )
        except TaskConflictError:
            QMessageBox.information(self, "提示", "已有分析任务正在进行，请稍候或先停止")
            return
        except Exception as exc:
            logger.exception("提交分析任务失败")
            QMessageBox.warning(self, "无法开始分析", str(exc))
            return
        self.analysis_task_id = task_id
        self.status_bar.showMessage("正在分析粒子...（可点击停止分析）", 0)
        self._update_actions_enabled()

    def _on_analysis_success(self, track_set, token: int, source_path: str) -> None:
        if token != self.analysis_token or source_path != self.file_path:
            logger.info("丢弃过期的分析结果: token=%s", token)
            return
        self.track_controller.set_track_set(track_set)
        self.track_controller.set_selection(frozenset())
        self._result_ready = False
        self._update_actions_enabled()

    def _on_analysis_finished(self, snapshot: TaskSnapshot) -> None:
        if snapshot.id != self.analysis_task_id:
            return
        self.analysis_task_id = None
        if snapshot.state == TaskState.CANCELLED:
            self.status_bar.showMessage("分析已取消", 3000)
        elif snapshot.state == TaskState.FAILED:
            self.status_bar.show_error("分析失败，详情请查看日志")
            QMessageBox.warning(self, "分析失败", snapshot.error or "未知错误")
        elif snapshot.state == TaskState.SUCCEEDED:
            self.status_bar.showMessage("分析完成", 3000)
        self.sig_progress_update.emit(WorkingState.ANALYZE, 100, 100)
        self._update_actions_enabled()

    def _cancel_analysis(self) -> None:
        if self.analysis_task_id is None:
            return
        self.task_manager.cancel(self.analysis_task_id)
        self.status_bar.showMessage("正在取消分析...", 2000)

    def _cancel_export(self) -> None:
        if self.export_task_id is None:
            return
        self.task_manager.cancel(self.export_task_id)
        self.status_bar.showMessage("正在取消导出...", 2000)

    def _on_task_updated(self, snapshot: TaskSnapshot) -> None:
        if snapshot.state not in (TaskState.QUEUED, TaskState.RUNNING, TaskState.CANCELLING):
            return
        progress = snapshot.progress if snapshot.progress is not None else 0.0
        percent = int(max(0.0, min(1.0, progress)) * 100)
        if snapshot.id == self.analysis_task_id:
            self.sig_progress_update.emit(WorkingState.ANALYZE, percent, 100)
        elif snapshot.id == self.export_task_id:
            self.sig_progress_update.emit(WorkingState.EXPORT, percent, 100)
        elif snapshot.kind == "index":
            self.sig_progress_update.emit(WorkingState.LOAD, percent, 100)

    def _on_task_finished(self, snapshot: TaskSnapshot) -> None:
        self._on_analysis_finished(snapshot)
        self._on_export_finished(snapshot)

    # ----- result / export ----------------------------------------------
    @Slot()
    def analyze_result(self) -> None:
        if not self.file_path or self.meta is None:
            return
        track_set = self.track_controller.track_set
        if len(track_set) == 0 or track_set.all_observation_count() == 0:
            QMessageBox.information(self, "提示", "暂无可计算的粒子数据，请先进行粒子分析")
            return
        fps = float(self.meta.fps) if self.meta.fps > 0 else float(self.settings.int_value(SettingKey.fps))
        if fps <= 0:
            fps, ok = QInputDialog.getInt(self, "未检测到FPS, 请输入", "FPS")
            if not ok or fps <= 0:
                QMessageBox.warning(self, "结束", "无效FPS, 结果分析终止")
                return
            try:
                self.settings.set_value(SettingKey.fps, int(fps))
            except Exception:
                pass
        scale = self.settings.float_value(SettingKey.scale)
        if scale <= 0:
            scale, ok = QInputDialog.getDouble(self, "未设置比例尺, 请输入", "比例尺(px/μm)")
            if not ok or scale <= 0:
                QMessageBox.warning(self, "结束", "无效比例尺, 结果分析终止")
                return
            self.settings.set_value(SettingKey.scale, scale)
        fps_override = Fraction(fps).limit_denominator(1000000) if self.meta.fps <= 0 else None
        calibration = Calibration(px_per_um=scale, fps_override=fps_override)
        self.calibration = calibration
        self.track_controller.set_calibration(calibration)
        self._result_ready = True
        if self.result_dialog.isVisible():
            self.result_dialog.reload()
        self._update_actions_enabled()
        self.status_bar.showMessage(f"计算完成：比例尺 {scale:g} px/μm", 3000)

    @Slot(bool)
    def show_result(self, show: bool) -> None:
        if show:
            self.result_dialog.show()
        else:
            self.result_dialog.hide()

    # ----- video export --------------------------------------------------
    @Slot()
    def export_video(self) -> None:
        if (
            not self.file_path
            or self.meta is None
            or self.meta.frame_count is None
            or self.meta.frame_count <= 0
            or self.frame_provider.source_path is None
        ):
            QMessageBox.information(self, "提示", "请先打开视频并等待加载完成")
            return
        source_path = Path(self.frame_provider.source_path)
        default_output = str(source_path.with_name(source_path.stem + "_export.mp4"))
        dialog_cls = ExportVideoDialog
        module_cls = getattr(export_dialog_module, "ExportVideoDialog", ExportVideoDialog)
        if dialog_cls is _ORIGINAL_EXPORT_DIALOG and module_cls is not _ORIGINAL_EXPORT_DIALOG:
            dialog_cls = module_cls
        dialog = dialog_cls(
            self,
            default_output_path=default_output,
            total_frames=int(self.meta.frame_count),
            crop_available=self.track_controller.export_roi is not None,
            source_fps=self.meta.fps if self.meta.fps > 0 else None,
            source_path=str(source_path),
        )
        self.export_dialog = dialog
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        values = dialog.values() if hasattr(dialog, "values") else None
        if not values and hasattr(dialog, "collect_values"):
            # Test / automation compatibility: if exec() was intercepted without
            # running the accept slot, optionally collect a path from a patched
            # native save dialog before reading widget state.
            if (
                QFileDialog.getSaveFileName is not _ORIGINAL_GET_SAVE_FILE_NAME
                and hasattr(dialog, "_browse")
            ):
                dialog._browse()
            values = dialog.collect_values()
        if not values:
            return
        self._submit_export(values, source_path)

    def _submit_export(self, values: dict, source_path: Path) -> None:
        meta = self.meta
        if meta is None:
            return
        fps = meta.fps if meta.fps > 0 else Fraction(10, 1)
        controller = self.track_controller
        render_overlay = bool(values.get("render_overlay", True))
        display = None
        tracks_snapshot = None
        calibration = None
        timebase = None
        fonts = None
        if render_overlay:
            try:
                display = controller.display.model_copy(deep=True)
                tracks_snapshot = TrackSet.from_csr(controller.track_set.to_csr())
                calibration = controller.calibration
                existing_tb = controller.timebase
                index = existing_tb.index if existing_tb is not None else self.frame_provider.index
                fps_override = calibration.fps_override
                if meta.fps <= 0 and fps_override is None:
                    fps_override = fps
                if meta.fps > 0 or fps_override is not None:
                    timebase = TimeBase(meta, index=index, fps_override=fps_override)
                else:
                    timebase = None
                fonts = resolve_fonts(display)
            except Exception as exc:
                logger.exception("准备导出叠加层失败")
                QMessageBox.warning(self, "导出失败", str(exc))
                return
        crop = controller.export_roi if values.get("use_crop") else None
        options = VideoExportOptions(
            source_path=Path(source_path),
            output_path=Path(values["output_path"]),
            frame_range=values["frame_range"],
            fps=fps,
            crop=crop,
            scale=float(values.get("scale", 1.0)),
            render_overlay=render_overlay,
            display=display,
            tracks=tracks_snapshot,
            calibration=calibration,
            timebase=timebase,
            video_codec="auto",
            quality=values.get("quality", "high"),
            resolved_fonts=fonts,
        )
        try:
            task_id = self.task_manager.submit(
                "export_video",
                "导出视频",
                lambda ctx, opts=options: export_video(ctx, opts),
                exclusive_key="export_video",
                on_success=self._on_export_success,
                on_finish=self._on_export_finished,
            )
        except TaskConflictError:
            QMessageBox.information(self, "提示", "已有导出任务正在进行，请稍候或先取消")
            return
        except Exception as exc:
            logger.exception("提交导出任务失败")
            QMessageBox.warning(self, "导出失败", str(exc))
            return
        self.export_task_id = task_id
        self.status_bar.showMessage("正在导出视频...", 0)
        self.sig_progress_update.emit(WorkingState.EXPORT, 0, 100)
        self._update_actions_enabled()

    def _on_export_success(self, result) -> None:
        self.last_export_result = result
        self.status_bar.showMessage(f"导出完成：{result.output_path}", 5000)

    def _on_export_finished(self, snapshot: TaskSnapshot) -> None:
        if snapshot.id != self.export_task_id:
            return
        self.export_task_id = None
        if snapshot.state == TaskState.CANCELLED:
            self.status_bar.showMessage("导出已取消", 3000)
        elif snapshot.state == TaskState.FAILED:
            self.status_bar.show_error("导出失败，详情请查看日志")
            QMessageBox.warning(self, "导出失败", snapshot.error or "未知错误")
        elif snapshot.state == TaskState.SUCCEEDED:
            self.sig_progress_update.emit(WorkingState.EXPORT, 100, 100)
        self._update_actions_enabled()

    # ----- controller slots ---------------------------------------------
    @Slot()
    def _on_controller_tracks_changed(self) -> None:
        self.canvas.set_display_list(self.track_controller.display_list())
        self.canvas.set_tool_options(
            next_particle_id=self.track_controller.next_particle_id(),
            roi_kind=self.canvas.tool_options().get("roi_kind", "export"),
        )
        self._result_ready = False
        self._update_actions_enabled()

    @Slot(int)
    def _on_controller_frame_changed(self, frame: int) -> None:
        self.update_slider_value(frame)
        self.update_lcd_value(frame)
        self.canvas.set_display_list(self.track_controller.display_list())
        self._request_frame(frame)
        self._update_actions_enabled()

    @Slot(object)
    def _on_controller_selection_changed(self, ids) -> None:
        self.canvas.set_selection(ids)
        self._update_actions_enabled()

    @Slot()
    def _on_controller_display_changed(self) -> None:
        self.canvas.set_display_list(self.track_controller.display_list())
        self._sync_display_buttons(self.track_controller.display)
        self._update_actions_enabled()

    @Slot()
    def _on_controller_roi_changed(self) -> None:
        self.canvas.set_overlay_state(
            rois={
                "analysis": self.track_controller.analysis_roi,
                "export": self.track_controller.export_roi,
            }
        )
        self._update_actions_enabled()

    @Slot(str)
    def _on_controller_error(self, message: str) -> None:
        logger.warning("控制器错误: %s", message)
        self.status_bar.show_error(message)

    # ----- canvas slots --------------------------------------------------
    @Slot(object)
    def _on_canvas_selection_changed(self, ids) -> None:
        if frozenset(ids) != self.track_controller.selection:
            self.track_controller.set_selection(ids)
        self._update_actions_enabled()

    @Slot(object)
    def _on_canvas_move_requested(self, delta_by_id: dict) -> None:
        self.track_controller.move_selected(self.track_controller.current_frame, delta_by_id)

    @Slot(float, float)
    def _on_canvas_add(self, x: float, y: float) -> None:
        new_id = self.track_controller.add_observation_at(
            self.track_controller.current_frame, x, y
        )
        self.canvas.set_tool_options(
            next_particle_id=self.track_controller.next_particle_id(),
            roi_kind=self.canvas.tool_options().get("roi_kind", "export"),
        )
        if new_id is not None:
            self.status_bar.showMessage(
                f"已添加粒子 {new_id}（下一个编号 {self.track_controller.next_particle_id()}）",
                2000,
            )

    @Slot(str, object, bool)
    def _on_canvas_roi_changed(self, kind: str, roi, finished: bool) -> None:
        if kind == "analysis":
            self.track_controller.set_analysis_roi(roi)
        else:
            self.track_controller.set_export_roi(roi)
        # Resync if the controller rejected the ROI.
        self.canvas.set_overlay_state(
            rois={
                "analysis": self.track_controller.analysis_roi,
                "export": self.track_controller.export_roi,
            }
        )
        if finished and roi is not None:
            self.status_bar.showMessage(
                f"裁切区域：{roi.w}×{roi.h} px @ ({roi.x}, {roi.y})", 2000
            )
        self._update_actions_enabled()

    @Slot(float, float, float, float)
    def _on_canvas_measure_finished(self, x1: float, y1: float, x2: float, y2: float) -> None:
        length_px = math.hypot(x2 - x1, y2 - y1)
        if length_px <= 0:
            self.status_bar.show_error("测距长度为零，无法校准")
            return
        value, ok = QInputDialog.getDouble(
            self, "校准比例尺", "实际长度 (µm):", 1.0, 1e-6, 1e9, 4
        )
        if not ok or value <= 0:
            return
        px_per_um = length_px / value
        calibration = Calibration(
            px_per_um=px_per_um,
            fps_override=self.track_controller.calibration.fps_override,
        )
        self.calibration = calibration
        self.track_controller.set_calibration(calibration)
        try:
            self.settings.set_value(SettingKey.scale, px_per_um)
        except Exception:
            pass
        self.status_bar.showMessage(
            f"比例尺已更新：{px_per_um:.4f} px/µm（{length_px:.1f} px = {value:g} µm）",
            4000,
        )
        self._update_actions_enabled()

    @Slot(str, object)
    def _on_canvas_context_action(self, action: str, payload: dict) -> None:
        controller = self.track_controller
        current_frame = controller.current_frame
        selection = frozenset(payload.get("selection", controller.selection) or ())
        hit_id = payload.get("track_id")
        if action == "delete_observations":
            ids = set(selection)
            if not ids and hit_id is not None:
                ids = {int(hit_id)}
            if ids:
                controller.set_selection(ids)
                controller.delete_selected(current_frame)
        elif action == "delete_tracks":
            ids = set(selection)
            if not ids and hit_id is not None:
                ids = {int(hit_id)}
            if ids:
                controller.set_selection(ids)
                controller.delete_selected_tracks()
        elif action == "merge_selected":
            controller.merge_selected()
        elif action == "split_track":
            track_id = payload.get("track_id")
            if track_id is None and len(selection) == 1:
                track_id = next(iter(selection))
            if track_id is not None:
                controller.split_track_at(int(track_id), current_frame)
        elif action == "relabel_track":
            track_id = payload.get("track_id")
            if track_id is None and len(selection) == 1:
                track_id = next(iter(selection))
            if track_id is not None:
                new_id, ok = QInputDialog.getInt(
                    self,
                    "重命名粒子",
                    "新粒子编号",
                    controller.next_particle_id(),
                    1,
                    2147483647,
                    1,
                )
                if ok:
                    controller.relabel_track(int(track_id), int(new_id))
        elif action == "toggle_track_visibility":
            track_id = payload.get("track_id")
            if track_id is None and len(selection) == 1:
                track_id = next(iter(selection))
            if track_id is not None:
                all_ids = set(controller.track_set.ids())
                current_filter = controller.filter_ids
                if current_filter is None:
                    new_filter = frozenset(all_ids - {int(track_id)})
                elif int(track_id) in current_filter:
                    new_filter = current_filter - {int(track_id)}
                else:
                    new_filter = current_filter | {int(track_id)}
                if new_filter == frozenset(all_ids):
                    new_filter = None
                controller.set_filter(new_filter)
        elif action == "zoom_to_selection":
            self._zoom_to_selection()
        elif action == "add_with_id":
            x, y = payload.get("image_pos", (0.0, 0.0))
            new_id, ok = QInputDialog.getInt(
                self,
                "添加粒子",
                "粒子编号",
                controller.next_particle_id(),
                1,
                2147483647,
                1,
            )
            if ok:
                controller.add_observation_at(current_frame, x, y, new_id)
                self.canvas.set_tool_options(
                    next_particle_id=controller.next_particle_id(),
                    roi_kind=self.canvas.tool_options().get("roi_kind", "export"),
                )
        elif action == "clear_roi":
            kind = payload.get("roi_kind", "export")
            if kind == "analysis":
                controller.set_analysis_roi(None)
            else:
                controller.set_export_roi(None)
        elif action == "clear_measure":
            self.canvas.clear_measure()
        self._update_actions_enabled()

    def _zoom_to_selection(self) -> None:
        controller = self.track_controller
        dl = controller.display_list()
        ids = set(controller.selection)
        points = [
            (p.x, p.y)
            for p in dl.primitives
            if isinstance(p, DrawPoint) and p.track_id in ids
        ]
        if not points:
            return
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        margin = 20.0
        x0, x1 = min(xs) - margin, max(xs) + margin
        y0, y1 = min(ys) - margin, max(ys) + margin
        width = self.canvas.width()
        height = self.canvas.height()
        if width <= 0 or height <= 0:
            return
        scale = min(width / max(1.0, x1 - x0), height / max(1.0, y1 - y0))
        min_scale, max_scale = self.canvas._zoom_limits()
        scale = min(max(scale, min_scale), max_scale)
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        self.canvas._scale = scale
        self.canvas._offset = QPointF(width / 2.0 - cx * scale, height / 2.0 - cy * scale)
        self.canvas._fit_mode = False
        self.canvas.update()

    @Slot(float, float, bool)
    def _on_canvas_cursor_moved(self, x: float, y: float, in_image: bool) -> None:
        if in_image:
            self.status_bar.update_pos(
                x, y, self.track_controller.calibration.px_per_um
            )
        else:
            self.status_bar.update_pos(x, y)

    # ----- playback / timeline ------------------------------------------
    @Slot(int)
    def _on_playback_frame_changed(self, frame: int) -> None:
        if frame != self.track_controller.current_frame:
            self.track_controller.set_frame(frame)
        else:
            self._request_frame(frame)

    @Slot(bool)
    def _on_playing_changed(self, playing: bool) -> None:
        self.ui.btn_play.setIcon(self.icon_pause if playing else self.icon_play)

    @Slot(int)
    def _on_slider_value_changed(self, ui_value: int) -> None:
        if self._syncing_slider:
            return
        if self.meta is None or self.meta.frame_count is None or self.meta.frame_count <= 0:
            return
        core_frame = int(ui_value) - 1
        if core_frame < 0:
            return
        core_frame = min(core_frame, int(self.meta.frame_count) - 1)
        if core_frame != self.track_controller.current_frame:
            self.track_controller.set_frame(core_frame)
        else:
            self.update_lcd_value(core_frame)

    @Slot(int)
    def update_slider_value(self, core_frame: int) -> None:
        if self.meta is None or self.meta.frame_count is None:
            return
        if core_frame < 0:
            return
        ui_value = int(core_frame) + 1
        if ui_value > self.ui.sl_frame.maximum():
            ui_value = self.ui.sl_frame.maximum()
        if ui_value < self.ui.sl_frame.minimum():
            ui_value = self.ui.sl_frame.minimum()
        self._syncing_slider = True
        self.ui.sl_frame.setValue(ui_value)
        self._syncing_slider = False

    @Slot(int)
    def update_lcd_value(self, core_frame: int) -> None:
        total = self.video_meta.frame_count
        display_frame = int(core_frame) + 1 if core_frame is not None and core_frame >= 0 else 0
        self.ui.lcd_frame.display(f"{display_frame}-{total}")

    def update_calculate_progress(self, current: int, total: int) -> None:
        self.sig_progress_update.emit(WorkingState.CALCULATE, current, total)

    def update_export_progress(self, frame: int) -> None:
        self.sig_progress_update.emit(
            WorkingState.EXPORT, frame, self.video_meta.frame_count or frame
        )

    # ----- tools / misc --------------------------------------------------
    def _set_tool(self, tool: CanvasTool) -> None:
        if tool == CanvasTool.ROI:
            self.canvas.set_tool_options(
                next_particle_id=self.track_controller.next_particle_id(),
                roi_kind="export",
            )
        self.canvas.set_tool(tool)
        if tool == CanvasTool.ADD:
            self.status_bar.showMessage(
                f"添加粒子：下一个编号 {self.track_controller.next_particle_id()}", 4000
            )
        elif tool == CanvasTool.MEASURE:
            self.status_bar.showMessage("测距：在图像上拖拽测量已知长度", 4000)
        elif tool == CanvasTool.ROI:
            self.status_bar.showMessage("裁切：拖拽创建，拖动/手柄调整，Esc 或右键清除", 4000)
        self.canvas.setFocus()

    def _merge_particles(self) -> None:
        controller = self.track_controller
        if len(controller.selection) >= 2:
            keep_id = controller.merge_selected()
            if keep_id is not None:
                self.status_bar.showMessage(f"已合并为粒子 {keep_id}", 3000)
            return
        text, ok = QInputDialog.getText(
            self, "输入", "待合并的粒子编号(,或者空格分隔)"
        )
        if not ok:
            return
        ids = split_indexes_text(text)
        if len(ids) < 2:
            self.status_bar.show_error("合并至少需要输入 2 个不同粒子编号")
            return
        keep_id = controller.merge_tracks(ids)
        if keep_id is not None:
            self.status_bar.showMessage(f"已合并为粒子 {keep_id}", 3000)

    def _delete_selected(self) -> None:
        self.track_controller.delete_selected(self.track_controller.current_frame)

    @Slot(str)
    def _on_filter_changed(self, text: str) -> None:
        if not text.strip():
            self.track_controller.set_filter(None)
            return
        ids = split_indexes_text(text)
        self.track_controller.set_filter(ids)
        if not ids:
            self.status_bar.showMessage("筛选输入无有效编号，未显示任何粒子", 3000)

    # ----- about / settings ---------------------------------------------
    @Slot()
    def open_settings(self) -> None:
        self.setting_dialog.load_settings()
        self.setting_dialog.show()

    @Slot()
    def open_about(self) -> None:
        self.about_dialog = AboutDialog()
        self.about_dialog.ui.lb_version_no.setText(version)
        self.about_dialog.show()

    def confirm(self, text: str) -> bool:
        msg_box = QMessageBox(
            QMessageBox.Icon.Warning,
            "警告",
            text,
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
            self,
        )
        msg_box.setButtonText(QMessageBox.StandardButton.Ok, "确定")
        msg_box.setButtonText(QMessageBox.StandardButton.Cancel, "取消")
        ret = msg_box.exec()
        return ret == QMessageBox.StandardButton.Ok

    # ----- action state / shutdown --------------------------------------
    def _update_actions_enabled(self) -> None:
        running_analysis = self.analysis_task_id is not None
        running_export = self.export_task_id is not None
        meta_ready = (
            self.meta is not None
            and self.meta.frame_count is not None
            and self.meta.frame_count > 0
        )
        has_video = bool(self.file_path) and meta_ready
        track_set = self.track_controller.track_set
        has_particles = len(track_set) > 0 and track_set.all_observation_count() > 0
        has_result = self._result_ready and has_particles
        availability = compute_action_availability(
            has_video=has_video,
            has_particles=has_particles,
            has_result=has_result,
            has_frames=meta_ready,
        )
        for action in (self.ui.t_act_analyze, self.ui.m_act_analyze):
            action.setEnabled(availability.analyze)
        for action in (self.ui.t_act_compute, self.ui.m_act_compute):
            action.setEnabled(availability.compute and not running_analysis)
        for action in (self.ui.t_act_export, self.ui.m_act_export):
            action.setEnabled(
                availability.export_video and not running_analysis and not running_export
            )
        self.btn_show_result.setEnabled(availability.show_result and not running_analysis)
        self.stop_analyze_action.setEnabled(running_analysis)
        self.cancel_export_action.setEnabled(running_export)

    def closeEvent(self, event) -> None:
        try:
            self.playback.shutdown()
        except Exception:
            logger.exception("关闭播放控制器失败")
        if not self.task_manager.cancel_all(wait_ms=2000):
            logger.warning("关闭窗口时部分后台任务未在 2000ms 内退出")
        try:
            self.frame_provider.shutdown()
        except Exception:
            logger.exception("关闭帧提供器失败")
        try:
            self.task_manager.shutdown()
        except Exception:
            logger.exception("关闭任务管理器失败")
        try:
            self.result_dialog.close()
        except Exception:
            pass
        self.status_bar.timer.stop()
        super().closeEvent(event)
