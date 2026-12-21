import os
import logging

from PySide6.QtWidgets import *
from PySide6.QtCore import Signal, QTimer, Slot, Qt
from PySide6.QtGui import QIcon, QAction

from src import version
from src.settings.settings import Settings
from src.settings.default_settings import SettingKey
from src.view.setting import SettingDialog
from src.view.analyze_result import ResultDialog
from src.view.about import AboutDialog
from src.view.status_bar import StatusBar
from src.view.video_scene import VideoScene
from src.ui.main_ui import Ui_main_window
from src.model.models import VideoMetaInfo
from src.model.enums import OperationMode, WorkingState
from src.util.action_state import compute_action_availability
from src.util.export_util import resolve_export_format
from qtracker.compat.legacy_runtime import build_analysis_params
from qtracker.core.models import Calibration, VideoMeta
from qtracker.engine.analysis_runner import run_analysis
from qtracker.engine.frame_provider import FrameProvider
from qtracker.engine.tasks import TaskConflictError, TaskManager, TaskSnapshot, TaskState

logger = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    sig_progress_update = Signal(WorkingState, int, int)

    def __init__(self, settings: Settings, task_manager: TaskManager = None,
                 frame_provider: FrameProvider = None):
        super().__init__()
        self.settings = settings
        self.ui = Ui_main_window()
        self.ui.setupUi(self)
        self.status_bar = StatusBar()
        self.setup_status_bar()

        self.icon_play = QIcon(':/icon/play')
        self.icon_pause = QIcon(':/icon/pause')
        self.resize(settings.int_value(SettingKey.main_width), settings.int_value(SettingKey.main_height))
        self.setting_dialog = SettingDialog(settings)

        self.file_path = None
        self.meta: VideoMeta | None = None
        self.video_meta = VideoMetaInfo()
        self.calibration = Calibration()
        self.analysis_task_id: str | None = None
        self.analysis_token = 0
        self._auto_analyze_pending = False
        self._syncing_slider = False

        self.task_manager = task_manager if task_manager is not None else TaskManager(parent=self)
        self.frame_provider = (
            frame_provider
            if frame_provider is not None
            else FrameProvider(task_manager=self.task_manager, parent=self)
        )

        self.scene = VideoScene(self, self.settings)
        self.scene.set_frame_provider(self.frame_provider)
        self.ui.gv_video.setScene(self.scene)
        self.result_dialog = ResultDialog(self.scene)
        self.about_dialog = None

        self.play_timer = QTimer(self)
        self.playing = False
        self.waiting_dialog = None

        # Stop-analysis action (added to the existing toolbar/menu)
        self.stop_analyze_action = QAction('停止分析', self)
        self.stop_analyze_action.setEnabled(False)
        self.stop_analyze_action.triggered.connect(self._cancel_analysis)
        try:
            self.ui.tool_bar.addAction(self.stop_analyze_action)
            self.ui.menu_file.addAction(self.stop_analyze_action)
        except Exception:
            pass

        self.setup_connects()
        self._update_actions_enabled()

    def setup_status_bar(self):
        self.setStatusBar(self.status_bar)

    def setup_connects(self) -> None:
        # menu / toolbar actions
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
        # status bar
        self.sig_progress_update.connect(self.status_bar.update_progress)
        # settings
        self.setting_dialog.sig_display_settings_changed.connect(self.scene.refresh_items)
        # engine / frame provider
        self.task_manager.sig_task_updated.connect(self._on_task_updated)
        self.task_manager.sig_task_finished.connect(self._on_task_finished)
        self.frame_provider.sig_meta_updated.connect(self._on_meta_updated)
        # scene
        self.scene.sig_export_start.connect(self._on_export_start)
        self.scene.sig_export_frame.connect(self._on_export_frame)
        self.scene.sig_export_frame.connect(self.update_export_progress)
        self.scene.sig_export_finish.connect(self.export_finished)
        self.scene.sig_export_failed.connect(self.export_failed)
        self.scene.sig_frame_changed.connect(self.update_lcd_value)
        self.scene.sig_frame_changed.connect(self.update_slider_value)
        self.scene.sig_calculate_particle.connect(self.update_calculate_progress)
        self.scene.sig_mouse_move.connect(self.status_bar.update_pos)
        self.scene.sig_frame_error.connect(self._on_frame_error)
        self.ui.sl_frame.valueChanged.connect(self._on_slider_value_changed)
        self.ui.btn_play.clicked.connect(self.play_video)
        self.play_timer.timeout.connect(self.scene.change_to_next_frame)
        # canvas buttons
        self.ui.gv_video.btn_group.ui.btn_add.clicked.connect(
            lambda checked: self.scene.update_mode(OperationMode.ADD))
        self.ui.gv_video.btn_group.ui.btn_move.clicked.connect(
            lambda checked: self.scene.update_mode(OperationMode.MOVE))
        self.ui.gv_video.btn_group.ui.btn_crop.clicked.connect(
            lambda checked: self.scene.update_mode(OperationMode.CROP))
        self.ui.gv_video.btn_group.ui.btn_combine.clicked.connect(self.scene.combine_particles)
        self.ui.gv_video.btn_group.ui.btn_show_particle.clicked.connect(self.scene.set_particle_visible)
        self.ui.gv_video.btn_group.ui.btn_show_mark.clicked.connect(self.scene.set_mark_visible)
        self.ui.gv_video.btn_group.ui.btn_show_trajectory.clicked.connect(self.scene.set_trajectory_visible)
        self.ui.gv_video.btn_group.ui.btn_show_frame_index.clicked.connect(self.scene.set_frame_label_visible)
        self.ui.gv_video.btn_group.ui.btn_show_result.clicked.connect(self.show_result)
        self.result_dialog.sig_closed.connect(
            lambda: self.ui.gv_video.btn_group.ui.btn_show_result.setChecked(False))
        self.ui.le_filter.textChanged.connect(self.scene.set_filter)

    # ----- file / metadata flow -----------------------------------------
    @Slot()
    def open_file(self) -> None:
        if self.file_path:
            if not self.confirm('该操作会清除所有数据, 是否继续'):
                return
        path, _ = QFileDialog.getOpenFileName(
            self, caption='Open File',
            filter='Video Files(*.mp4 *.avi *.mkv *.mov *.webm);;All File(*.*)')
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
        if self.playing:
            self.play_timer.stop()
            self.playing = False
            self.ui.btn_play.setIcon(self.icon_play)
        self.task_manager.cancel_all(wait_ms=3000)
        self.analysis_token += 1
        self.analysis_task_id = None
        self._auto_analyze_pending = True
        self.meta = None
        self.video_meta = VideoMetaInfo()
        self.calibration = Calibration()
        self.scene.clear_data()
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
            logger.exception('打开视频失败: %s', path)
            QMessageBox.warning(self, '打开失败', f'无法打开视频：{exc}')
            self._update_actions_enabled()
            return
        self._apply_meta(meta, request_first_frame=True)

    def _apply_meta(self, meta: VideoMeta, *, request_first_frame: bool) -> None:
        previous_count = self.video_meta.frame_count
        self.meta = meta
        fps = float(meta.fps)
        frame_count = int(meta.frame_count) if meta.frame_count is not None else 0
        self.video_meta = VideoMetaInfo(meta.width, meta.height, fps, frame_count)
        try:
            self.settings.set_value(SettingKey.fps, int(round(fps)) if fps > 0 else 0)
        except Exception:
            pass
        self.scene.set_frame_count(frame_count)
        self._syncing_slider = True
        if frame_count > 0:
            self.ui.sl_frame.setEnabled(True)
            self.ui.sl_frame.setMinimum(1)
            self.ui.sl_frame.setMaximum(frame_count)
            current = self.scene.current_frame_index
            if current is None or current < 0:
                current = 0
            current = min(current, frame_count - 1)
            self.ui.sl_frame.setValue(current + 1)
            self._syncing_slider = False
            self.update_lcd_value(current)
            if request_first_frame and self.scene.displayed_frame_index < 0:
                self.scene.change_display(0)
        else:
            self.ui.sl_frame.setEnabled(False)
            self.ui.sl_frame.setValue(0)
            self._syncing_slider = False
            self.update_lcd_value(-1)
            self.status_bar.showMessage('正在读取视频信息...', 0)
            if request_first_frame:
                self.scene.change_display(0)
        self._update_actions_enabled()
        if frame_count > 0 and previous_count == 0:
            self.status_bar.showMessage('', 0)
        self._maybe_start_auto_analysis()

    @Slot(object, object)
    def _on_meta_updated(self, meta: VideoMeta, index) -> None:
        if self.file_path is None or self.meta is None:
            return
        if self.frame_provider.meta is not None:
            # Keep provider's exact meta; provider only emits for current generation.
            pass
        self._apply_meta(meta, request_first_frame=False)

    def _maybe_start_auto_analysis(self) -> None:
        if not self._auto_analyze_pending:
            return
        if self.meta is None or self.meta.frame_count is None or self.meta.frame_count <= 0:
            return
        self._auto_analyze_pending = False
        self._start_analysis()

    # ----- analysis ------------------------------------------------------
    def analyze_triggered(self, path: str) -> None:
        if not self.file_path:
            return
        if self.analysis_task_id is not None:
            if self.confirm('分析正在进行, 是否停止当前分析?'):
                self._cancel_analysis()
            return
        if self.meta is None or self.meta.frame_count is None:
            QMessageBox.information(self, '提示', '正在读取视频信息，请稍候')
            return
        if self.scene.data_helper.has_particles():
            if not self.confirm('该操作会清除所有粒子数据, 是否继续'):
                return
        self._start_analysis()

    def _start_analysis(self) -> None:
        if self.meta is None or self.file_path is None:
            return
        if self.meta.frame_count is None or self.meta.frame_count <= 0:
            QMessageBox.information(self, '提示', '正在读取视频信息，请稍候')
            return
        try:
            params = build_analysis_params(self.settings, self.meta)
        except Exception as exc:
            logger.exception('构建分析参数失败')
            QMessageBox.warning(self, '无法开始分析', str(exc))
            return

        self.analysis_token += 1
        token = self.analysis_token
        source_path = self.file_path
        self.scene.data_helper.clear()
        self.scene.refresh_items()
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
            QMessageBox.information(self, '提示', '已有分析任务正在进行，请稍候或先停止')
            return
        except Exception as exc:
            logger.exception('提交分析任务失败')
            QMessageBox.warning(self, '无法开始分析', str(exc))
            return
        self.analysis_task_id = task_id
        self.status_bar.showMessage('正在分析粒子...（可点击停止分析）', 0)
        self._update_actions_enabled()

    def _on_analysis_success(self, track_set, token: int, source_path: str) -> None:
        if token != self.analysis_token or source_path != self.file_path:
            logger.info('丢弃过期的分析结果: token=%s', token)
            return
        self.scene.data_helper.load_track_set(track_set)
        self.scene.refresh_items()
        self._update_actions_enabled()

    def _on_analysis_finished(self, snapshot: TaskSnapshot) -> None:
        if snapshot.id != self.analysis_task_id:
            return
        self.analysis_task_id = None
        if snapshot.state == TaskState.CANCELLED:
            self.status_bar.showMessage('分析已取消', 3000)
        elif snapshot.state == TaskState.FAILED:
            self.status_bar.showMessage('分析失败，详情请查看日志', 5000)
            QMessageBox.warning(self, '分析失败', snapshot.error or '未知错误')
        elif snapshot.state == TaskState.SUCCEEDED:
            self.status_bar.showMessage('分析完成', 3000)
        self.sig_progress_update.emit(WorkingState.ANALYZE, 100, 100)
        self._update_actions_enabled()

    def _cancel_analysis(self) -> None:
        if self.analysis_task_id is None:
            return
        self.task_manager.cancel(self.analysis_task_id)
        self.status_bar.showMessage('正在取消分析...', 2000)

    def _on_task_updated(self, snapshot: TaskSnapshot) -> None:
        if snapshot.id != self.analysis_task_id:
            return
        if snapshot.state in (TaskState.QUEUED, TaskState.RUNNING, TaskState.CANCELLING):
            progress = snapshot.progress if snapshot.progress is not None else 0.0
            percent = int(max(0.0, min(1.0, progress)) * 100)
            self.sig_progress_update.emit(WorkingState.ANALYZE, percent, 100)

    def _on_task_finished(self, snapshot: TaskSnapshot) -> None:
        self._on_analysis_finished(snapshot)

    def _on_frame_error(self, message: str) -> None:
        logger.warning('%s', message)
        self.status_bar.showMessage(message, 5000)

    # ----- result / export ----------------------------------------------
    @Slot()
    def analyze_result(self) -> None:
        if not self.file_path or self.meta is None:
            return
        if not self.scene.data_helper.has_particles():
            QMessageBox.information(self, '提示', '暂无可计算的粒子数据，请先进行粒子分析')
            return
        if self.confirm('该操作会清除所有计算数据, 是否继续'):
            pass
        else:
            return
        fps = float(self.meta.fps) if self.meta.fps > 0 else float(self.settings.int_value(SettingKey.fps))
        if fps <= 0:
            fps, ok = QInputDialog.getInt(self, '未检测到FPS, 请输入', 'FPS')
            if not ok or fps <= 0:
                QMessageBox.warning(self, '结束', '无效FPS, 结果分析终止')
                return
        scale = self.settings.float_value(SettingKey.scale)
        if scale <= 0:
            scale, ok = QInputDialog.getDouble(self, '未设置比例尺, 请输入', '比例尺(px/μm)')
            if not ok or scale <= 0:
                QMessageBox.warning(self, '结束', '无效比例尺, 结果分析终止')
                return
            self.settings.set_value(SettingKey.scale, scale)
        self.calibration = Calibration(px_per_um=scale)
        self.scene.data_helper.analyze(fps, scale)
        self._update_actions_enabled()

    @Slot(bool)
    def show_result(self, show: bool) -> None:
        self.result_dialog.show() if show else self.result_dialog.hide()

    @Slot()
    def export_video(self) -> None:
        if not self.file_path or self.meta is None or not self.scene.has_frames():
            QMessageBox.information(self, '提示', '请先打开视频并等待加载完成')
            return
        file_name, _ = QFileDialog.getSaveFileName(
            self, 'Export Video', '',
            filter='AVI File(*.avi);;FLV File(*.flv);;OGV File(*.ogv)')
        if not file_name:
            return
        file_path = os.path.join('', file_name)
        try:
            resolve_export_format(file_path)
        except ValueError as exc:
            QMessageBox.warning(self, '导出失败', str(exc))
            return
        self.waiting_dialog = QProgressDialog(self)
        self.waiting_dialog.setAutoClose(False)
        self.waiting_dialog.setWindowTitle('请稍候')
        self.waiting_dialog.setLabelText('正在导出...')
        self.waiting_dialog.setMinimumDuration(100)
        self.waiting_dialog.setWindowModality(Qt.WindowModality.WindowModal)
        self.waiting_dialog.setStyleSheet(
            u'QProgressBar{text-align: center;border: 1px;background: rgba(0,0,0,0)} '
            u'QProgressBar::chunk{background: #22cc4a}')
        self.waiting_dialog.setAutoReset(False)
        btn = QPushButton('关闭')
        btn.setEnabled(False)
        self.waiting_dialog.setCancelButton(btn)
        self.waiting_dialog.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        self.waiting_dialog.show()
        self.scene.export(file_path, self.meta.fps if self.meta.fps > 0 else 10)

    @Slot(int)
    def _on_export_start(self, total: int) -> None:
        if self.waiting_dialog is not None:
            self.waiting_dialog.setRange(0, total)

    @Slot(int)
    def _on_export_frame(self, frame: int) -> None:
        if self.waiting_dialog is not None:
            self.waiting_dialog.setValue(frame)

    @Slot()
    def export_finished(self) -> None:
        if self.waiting_dialog is None:
            return
        self.waiting_dialog.setLabelText('导出完成')
        close_btn = QPushButton('关闭')
        close_btn.clicked.connect(self.waiting_dialog.close)
        self.waiting_dialog.setCancelButton(close_btn)

    @Slot(str)
    def export_failed(self, message: str) -> None:
        if self.waiting_dialog is not None:
            self.waiting_dialog.close()
            self.waiting_dialog = None
        QMessageBox.warning(self, '导出失败', message)

    # ----- playback / timeline ------------------------------------------
    @Slot()
    def play_video(self) -> None:
        if self.playing:
            self.play_timer.stop()
            self.playing = False
            self.ui.btn_play.setIcon(self.icon_play)
        else:
            fps = self.video_meta.fps
            if fps and fps > 0 and self.scene.frame_count > 0:
                self.play_timer.setInterval(max(1, int(1000 / fps)))
                self.play_timer.start()
                self.playing = True
                self.ui.btn_play.setIcon(self.icon_pause)

    @Slot(int)
    def _on_slider_value_changed(self, ui_value: int) -> None:
        if self._syncing_slider:
            return
        if self.meta is None or self.meta.frame_count is None:
            return
        core_frame = int(ui_value) - 1
        if core_frame < 0:
            return
        core_frame = min(core_frame, int(self.meta.frame_count) - 1)
        self.scene.change_display(core_frame)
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
        self.ui.lcd_frame.display(f'{display_frame}-{total}')

    def update_calculate_progress(self, current: int, total: int) -> None:
        self.sig_progress_update.emit(WorkingState.CALCULATE, current, total)

    def update_export_progress(self, frame: int) -> None:
        self.sig_progress_update.emit(
            WorkingState.EXPORT, frame, self.video_meta.frame_count or frame
        )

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
        msg_box = QMessageBox(QMessageBox.Icon.Warning, '警告', text,
                              QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel, self)
        msg_box.setButtonText(QMessageBox.StandardButton.Ok, '确定')
        msg_box.setButtonText(QMessageBox.StandardButton.Cancel, '取消')
        ret = msg_box.exec()
        return ret == QMessageBox.StandardButton.Ok

    # ----- action state / shutdown --------------------------------------
    def _update_actions_enabled(self) -> None:
        running = self.analysis_task_id is not None
        meta_ready = self.meta is not None and self.meta.frame_count is not None and self.meta.frame_count > 0
        has_video = bool(self.file_path) and meta_ready
        availability = compute_action_availability(
            has_video=has_video,
            has_particles=self.scene.data_helper.has_particles(),
            has_result=bool(self.scene.data_helper.analyze_result),
            has_frames=self.scene.has_frames(),
        )
        for action in (self.ui.t_act_analyze, self.ui.m_act_analyze):
            action.setEnabled(availability.analyze)
        for action in (self.ui.t_act_compute, self.ui.m_act_compute):
            action.setEnabled(availability.compute and not running)
        for action in (self.ui.t_act_export, self.ui.m_act_export):
            action.setEnabled(availability.export_video and not running)
        self.ui.gv_video.btn_group.ui.btn_show_result.setEnabled(
            availability.show_result and not running
        )
        self.stop_analyze_action.setEnabled(running)

    def closeEvent(self, event) -> None:
        if self.playing:
            self.play_timer.stop()
            self.playing = False
        if not self.task_manager.cancel_all(wait_ms=2000):
            logger.warning('关闭窗口时部分后台任务未在 2000ms 内退出')
        try:
            self.frame_provider.shutdown()
        except Exception:
            logger.exception('关闭帧提供器失败')
        try:
            self.task_manager.shutdown()
        except Exception:
            logger.exception('关闭任务管理器失败')
        self.status_bar.timer.stop()
        super().closeEvent(event)
