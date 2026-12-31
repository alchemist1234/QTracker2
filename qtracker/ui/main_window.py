"""New main window shell for QTracker v3.4."""

from __future__ import annotations

import contextlib
import logging
import math
import queue
import threading
from pathlib import Path

import numpy as np
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QIcon, QImage, QKeySequence
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QTableView,
    QTextEdit,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from qtracker import __version__, app_paths
from qtracker.core import update as update_core
from qtracker.core.models import Calibration, FrameRange
from qtracker.core.params import AnalysisParams
from qtracker.ui.canvas import CanvasTool, CanvasWidget
from qtracker.ui.controllers import DocumentController
from qtracker.ui.dialogs import AboutDialog, ExportWizard, PreferencesDialog, SourceLocateDialog, UpdateDialog
from qtracker.ui.panels import ParticleListPanel, ResultsDock, TaskCenter
from qtracker.ui.panels.message_panel import MessagePanel
from qtracker.ui.panels.parameter_panel import ParameterPanel
from qtracker.ui.playback import LoopMode, PlaybackController
from qtracker.ui.theme import apply_theme, install_system_theme_watcher, themed_icon
from qtracker.ui.timeline import TimelineBar
from qtracker.ui.welcome_page import WelcomePage
from qtracker.ui.widgets import BusyOverlay, ToastWidget
from qtracker.ui.widgets.tool_window import (
    BottomToolWindow,
    ToolSplitter,
    ToolWindowFrame,
    ToolWindowStripButton,
)

logger = logging.getLogger(__name__)
try:
    import resources_rc  # noqa: F401
except Exception:
    resources_rc = None

VIDEO_FILTER = "视频文件 (*.mp4 *.avi *.mov *.mkv *.webm *.flv *.m4v);;所有文件 (*)"
PROJECT_FILTER = "QTracker 项目 (*.qtrk);;所有文件 (*)"


def _format_tenths(tenths: int) -> str:
    whole, frac = divmod(int(tenths), 10)
    return str(whole) if frac == 0 else f"{whole}.{frac}"


def format_duration_compact(ms: float) -> str:
    """Format elapsed time compactly: 850ms, 1.2s, 12s, 1.2m, 12m, 1.2h."""
    try:
        total_ms = max(0.0, float(ms))
    except (TypeError, ValueError):
        total_ms = 0.0
    rounded_ms = int(round(total_ms))
    if rounded_ms < 1000:
        return f"{rounded_ms}ms"
    seconds = total_ms / 1000.0
    tenths_s = int(round(seconds * 10))
    if tenths_s < 100:
        return f"{_format_tenths(tenths_s)}s"
    if tenths_s < 600:
        rounded_s = int(round(seconds))
        if rounded_s < 60:
            return f"{rounded_s}s"
    minutes = seconds / 60.0
    tenths_m = int(round(minutes * 10))
    if tenths_m < 100:
        return f"{_format_tenths(tenths_m)}m"
    if tenths_m < 600:
        rounded_m = int(round(minutes))
        if rounded_m < 60:
            return f"{rounded_m}m"
    hours = seconds / 3600.0
    tenths_h = int(round(hours * 10))
    if tenths_h < 100:
        return f"{_format_tenths(tenths_h)}h"
    return f"{int(round(hours))}h"


def _is_text_input(widget) -> bool:
    if widget is None:
        return False
    if isinstance(widget, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox, QComboBox)):
        return True
    if isinstance(widget, (QTableView,)):
        return True
    # QSpinBox internals are QLineEdit children; check focus ancestors too.
    try:
        parent = widget.parentWidget()
        while parent is not None:
            if isinstance(parent, (QAbstractSpinBox,)):
                return True
            parent = parent.parentWidget()
    except Exception:
        pass
    return False


class MainWindow(QMainWindow):
    def __init__(
        self,
        controller: DocumentController | None = None,
        parent: QWidget | None = None,
        *,
        app_settings=None,
        settings_path=None,
        task_manager=None,
        frame_provider=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("QTracker")
        with contextlib.suppress(Exception):
            self.setWindowIcon(QIcon(":/icon/favicon"))
        self.setAcceptDrops(True)
        self._syncing = False
        self._results_user_closed = False
        self._previous_tool_before_measure: CanvasTool | None = None
        self._task_summary_task_id: str | None = None
        self._sample_boxes: list = []
        self._tool_before_sample: CanvasTool | None = None
        self._left_tool_width = 260
        self._right_tool_width = 280
        self._bottom_expanded_height = 200
        self._unread_messages = 0
        self._applying_workspace_layout = False
        self._startup_update_queue: queue.Queue = queue.Queue()
        self._startup_update_seq = 0
        self._startup_update_timer = QTimer(self)
        self._startup_update_timer.setInterval(50)
        self._startup_update_timer.timeout.connect(self._poll_startup_update)

        if controller is None:
            controller = DocumentController(
                task_manager=task_manager,
                frame_provider=frame_provider,
                parent=self,
                app_settings=app_settings,
                app_settings_path=settings_path,
                dialog_parent=self,
            )
        else:
            controller.setParent(self)
            if getattr(controller, "dialog_parent", None) is None:
                controller.dialog_parent = self
        self.controller = controller
        self.document_controller = controller
        self.task_manager = controller.task_manager
        self.frame_provider = controller.frame_provider
        self.app_settings = controller.app_settings
        controller.set_thumbnail_provider(self._make_thumbnail_png)

        self._build_central()
        self._build_actions()
        self._build_menus()
        self._build_toolbar()
        self._build_status_bar()
        self._build_docks()
        self._build_playback()
        self.btn_play = self.timeline.play_button
        self.timeline_slider = self.timeline.slider
        self._connect_signals()
        self._overlay = BusyOverlay(self.centralWidget())
        self._overlay.hide()
        self._apply_settings_state()
        self._update_actions()
        self._on_document_changed()

    # ----- UI construction ----------------------------------------------
    def _build_central(self) -> None:
        self.stack = QStackedWidget(self)
        self.setCentralWidget(self.stack)
        self.welcome_page = WelcomePage(self)
        self.stack.addWidget(self.welcome_page)

        self.editor_page = QWidget(self)
        editor_layout = QVBoxLayout(self.editor_page)
        editor_layout.setContentsMargins(0, 0, 0, 0)
        editor_layout.setSpacing(0)

        self.main_v_splitter = ToolSplitter(Qt.Orientation.Vertical, self.editor_page)
        editor_layout.addWidget(self.main_v_splitter)

        self.top_area = QWidget(self.main_v_splitter)
        top_layout = QHBoxLayout(self.top_area)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(0)

        self.left_strip = ToolWindowStripButton(self.tr("粒子列表"), side="left", parent=self.top_area)
        self.left_strip.setToolTip(self.tr("显示/隐藏粒子列表"))
        top_layout.addWidget(self.left_strip)

        self.splitter = ToolSplitter(Qt.Orientation.Horizontal, self.top_area)
        top_layout.addWidget(self.splitter, 1)

        self.particle_list = ParticleListPanel()
        self.particle_list.setMinimumWidth(160)
        particle_max_width = max(160, self.particle_list.content_max_width())
        self.particle_list.setMaximumWidth(particle_max_width)
        self.left_window = ToolWindowFrame(self.tr("粒子列表"), self.particle_list, self.splitter)
        self.left_window.setMinimumWidth(164)
        self.left_window.setMaximumWidth(particle_max_width + 2)
        self._left_tool_width = min(self._left_tool_width, particle_max_width + 2)
        self.splitter.addWidget(self.left_window)

        center = QWidget(self.splitter)
        center_layout = QVBoxLayout(center)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.setSpacing(2)
        self.tool_options_bar = self._build_tool_options_bar(center)
        center_layout.addWidget(self.tool_options_bar)
        self.canvas = CanvasWidget(center)
        center_layout.addWidget(self.canvas, 1)
        self.timeline = TimelineBar(center)
        center_layout.addWidget(self.timeline)
        self.splitter.addWidget(center)
        self.center_panel = center

        self.parameter_panel = ParameterPanel(
            None,
            presets_dir=getattr(self.controller, "_presets_dir", None),
            bundled_presets_dir=getattr(self.controller, "_bundled_presets_dir", None),
        )
        self.right_window = ToolWindowFrame(self.tr("参数设置"), self.parameter_panel, self.splitter)
        self.right_window.setMaximumWidth(self.parameter_panel.maximumWidth() + 2)
        self.splitter.addWidget(self.right_window)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setStretchFactor(2, 0)
        self.splitter.setSizes([self._left_tool_width, 760, 280])

        self.right_strip = ToolWindowStripButton(self.tr("参数设置"), side="right", parent=self.top_area)
        self.right_strip.setToolTip(self.tr("显示/隐藏参数设置"))
        top_layout.addWidget(self.right_strip)

        self.bottom_tool_window = BottomToolWindow(self.main_v_splitter)
        self.main_v_splitter.addWidget(self.top_area)
        self.main_v_splitter.addWidget(self.bottom_tool_window)
        self.main_v_splitter.setStretchFactor(0, 1)
        self.main_v_splitter.setStretchFactor(1, 0)
        self.main_v_splitter.setSizes([600, self.bottom_tool_window.header_height()])

        self.left_window.sig_collapse_requested.connect(lambda: self._set_side_tool_visible("left", False))
        self.right_window.sig_collapse_requested.connect(lambda: self._set_side_tool_visible("right", False))
        self.left_strip.toggled.connect(lambda checked: self._set_side_tool_visible("left", bool(checked)))
        self.right_strip.toggled.connect(lambda checked: self._set_side_tool_visible("right", bool(checked)))
        self.bottom_tool_window.sig_hide_requested.connect(self._hide_bottom_tool_window)
        self.bottom_tool_window.sig_collapsed_changed.connect(self._on_bottom_collapsed_changed)
        self.bottom_tool_window.sig_tab_changed.connect(self._on_bottom_tab_changed)
        self.left_strip.setChecked(False)
        self.right_strip.setChecked(False)
        self.left_strip.hide()
        self.right_strip.hide()
        self.stack.addWidget(self.editor_page)

    def _build_tool_options_bar(self, parent: QWidget) -> QWidget:
        bar = QWidget(parent)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(4, 2, 4, 2)
        self.tool_status_label = QLabel(self.tr("选择：点击选择粒子，拖拽框选或移动"), bar)
        self.tool_status_label.setMinimumWidth(0)
        self.tool_status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.tool_status_label.setToolTip(self.tool_status_label.text())
        layout.addWidget(self.tool_status_label, 1)
        self.tool_options_stack = QStackedWidget(bar)
        layout.addWidget(self.tool_options_stack)
        # page 0 select
        p0 = QWidget(bar)
        l0 = QHBoxLayout(p0)
        l0.setContentsMargins(0, 0, 0, 0)
        self.selection_count_label = QLabel(self.tr("已选 0 个"), p0)
        l0.addWidget(self.selection_count_label)
        self.tool_options_stack.addWidget(p0)
        # page 1 add
        p1 = QWidget(bar)
        l1 = QHBoxLayout(p1)
        l1.setContentsMargins(0, 0, 0, 0)
        l1.addWidget(QLabel(self.tr("下一个编号"), p1))
        self.next_particle_id_spin = QSpinBox(p1)
        self.next_particle_id_spin.setRange(1, 2_147_483_647)
        self.next_particle_id_spin.setValue(1)
        l1.addWidget(self.next_particle_id_spin)
        self.tool_options_stack.addWidget(p1)
        # page 2 roi
        p2 = QWidget(bar)
        l2 = QHBoxLayout(p2)
        l2.setContentsMargins(0, 0, 0, 0)
        l2.addWidget(QLabel(self.tr("编辑目标"), p2))
        self.roi_kind_combo = QComboBox(p2)
        self.roi_kind_combo.addItem(self.tr("导出裁切"), "export")
        self.roi_kind_combo.addItem(self.tr("分析区域"), "analysis")
        l2.addWidget(self.roi_kind_combo)
        self.roi_clear_button = QPushButton(self.tr("清除"), p2)
        l2.addWidget(self.roi_clear_button)
        self.tool_options_stack.addWidget(p2)
        # page 3 measure
        p3 = QWidget(bar)
        l3 = QHBoxLayout(p3)
        l3.setContentsMargins(0, 0, 0, 0)
        l3.addWidget(QLabel(self.tr("测距：在图像上拖拽测量已知长度"), p3))
        self.tool_options_stack.addWidget(p3)
        # page 4 sample pick (instruction is shown in the shared tool status label)
        p4 = QWidget(bar)
        l4 = QHBoxLayout(p4)
        l4.setContentsMargins(0, 0, 0, 0)
        l4.addWidget(QLabel(self.tr("Alt 标记噪点"), p4))
        self.sample_clear_button = QPushButton(self.tr("清除样本"), p4)
        l4.addWidget(self.sample_clear_button)
        self.sample_exit_button = QPushButton(self.tr("退出拾取"), p4)
        self.sample_exit_button.setToolTip(f"{self.tr('退出拾取')} (Esc)")
        l4.addWidget(self.sample_exit_button)
        self.tool_options_stack.addWidget(p4)
        # page 5 pan / hand tool
        p5 = QWidget(bar)
        l5 = QHBoxLayout(p5)
        l5.setContentsMargins(0, 0, 0, 0)
        l5.addWidget(QLabel(self.tr("按住左键拖动画面"), p5))
        self.pan_fit_button = QPushButton(self.tr("适配窗口"), p5)
        l5.addWidget(self.pan_fit_button)
        self.tool_options_stack.addWidget(p5)
        self.pan_fit_button.clicked.connect(lambda _=False: self.canvas.fit_to_window())
        self.sample_clear_button.clicked.connect(self._clear_sample_boxes)
        self.sample_exit_button.clicked.connect(lambda: self._exit_sample_pick())
        self.next_particle_id_spin.valueChanged.connect(self._sync_canvas_tool_options)
        self.roi_kind_combo.currentIndexChanged.connect(self._sync_canvas_tool_options)
        self.roi_clear_button.clicked.connect(self._clear_current_roi)
        return bar

    def _action(
        self, text: str, slot=None, shortcut=None, *, icon=None, checkable=False, tooltip="", shortcut_context=None
    ):
        action = QAction(text, self)
        if shortcut is not None:
            action.setShortcut(shortcut if isinstance(shortcut, QKeySequence) else QKeySequence(shortcut))
        if shortcut_context is not None:
            action.setShortcutContext(shortcut_context)
        action.setCheckable(bool(checkable))
        tip = tooltip or text
        action.setToolTip(tip)
        action.setStatusTip(tip)
        action.setWhatsThis(tip)
        if icon:
            name = str(icon).rsplit("/", 1)[-1]
            action.setIcon(themed_icon(name))
        if slot is not None:
            action.triggered.connect(slot)
        return action

    def _build_actions(self) -> None:
        widget_ctx = Qt.ShortcutContext.WidgetShortcut
        self.action_open_video = self._action(
            self.tr("打开视频…"), self.open_video_dialog, QKeySequence("Ctrl+O"), icon=":/icon/video"
        )
        self.action_open_project = self._action(
            self.tr("打开项目…"), self.open_project_dialog, QKeySequence("Ctrl+Shift+O"), icon=":/icon/open_file"
        )
        self.action_close_project = self._action(self.tr("关闭项目"), self.close_project, icon=":/icon/close")
        self.action_save = self._action(
            self.tr("保存"), self.save_document, QKeySequence.StandardKey.Save, icon=":/icon/save"
        )
        self.action_save_as = self._action(self.tr("另存为…"), self.save_document_as, QKeySequence.StandardKey.SaveAs)
        self.action_export = self._action(
            self.tr("导出…"), lambda: self.open_export_wizard(), QKeySequence("Ctrl+E"), icon=":/icon/export"
        )
        self.action_exit = self._action(self.tr("退出"), self.close, QKeySequence.StandardKey.Quit)
        self.action_exit.setMenuRole(QAction.MenuRole.QuitRole)
        self.action_undo = self._action(
            self.tr("撤销"), self.controller.undo, QKeySequence.StandardKey.Undo, icon=":/icon/undo"
        )
        self.action_redo = self._action(
            self.tr("重做"), self.controller.redo, QKeySequence.StandardKey.Redo, icon=":/icon/redo"
        )
        self.action_delete = self._action(
            self.tr("删除所选观测"),
            self._delete_selected_observations,
            "Delete",
            tooltip=self.tr("删除当前帧所选观测 (Delete)"),
        )
        self.action_delete.setShortcutContext(widget_ctx)
        self.action_delete_tracks = self._action(self.tr("删除所选轨迹"), self._delete_selected_tracks, "Ctrl+Delete")
        self.action_delete_tracks.setShortcutContext(widget_ctx)
        self.action_select_all = self._action(self.tr("全选可见粒子"), self.select_all_visible, QKeySequence("Ctrl+A"))
        self.action_deselect = self._action(self.tr("取消选择"), self.clear_selection, QKeySequence("Ctrl+Shift+A"))
        self.action_tool_select = self._action(
            self.tr("选择/移动"),
            lambda: self._set_tool(CanvasTool.SELECT),
            "V",
            icon=":/icon/cursor",
            checkable=True,
            tooltip=self.tr("选择/移动 (V)"),
        )
        self.action_tool_pan = self._action(
            self.tr("手型移动"),
            lambda: self._set_tool(CanvasTool.PAN),
            "H",
            icon=":/icon/hand",
            checkable=True,
            tooltip=self.tr("手型移动 (H)"),
        )
        self.action_tool_add = self._action(
            self.tr("添加粒子"),
            lambda: self._set_tool(CanvasTool.ADD),
            "A",
            icon=":/icon/add",
            checkable=True,
            tooltip=self.tr("添加粒子 (A)"),
        )
        self.action_tool_roi = self._action(
            self.tr("ROI 区域"),
            lambda: self._set_tool(CanvasTool.ROI),
            "R",
            icon=":/icon/crop",
            checkable=True,
            tooltip=self.tr("ROI 区域 (R)"),
        )
        self.action_tool_measure = self._action(
            self.tr("测距校准"),
            lambda: self._set_tool(CanvasTool.MEASURE),
            "M",
            icon=":/icon/ray",
            checkable=True,
            tooltip=self.tr("测距校准 (M)"),
        )
        self.action_tool_sample = self._action(
            self.tr("拾取粒子"),
            lambda: self._set_tool(CanvasTool.SAMPLE_PICK),
            "P",
            icon=":/icon/sample_pick",
            checkable=True,
            tooltip=self.tr("拾取粒子样本自动调参 (P)"),
        )
        for act in (
            self.action_tool_select,
            self.action_tool_pan,
            self.action_tool_add,
            self.action_tool_roi,
            self.action_tool_measure,
            self.action_tool_sample,
        ):
            act.setShortcutContext(widget_ctx)
            act.setAutoRepeat(False)
        self.action_tool_select.setChecked(True)
        self.action_zoom_fit = self._action(self.tr("适配窗口"), self.canvas.fit_to_window, "F")
        self.action_zoom_fit.setShortcutContext(widget_ctx)
        self.action_zoom_100 = self._action(self.tr("100%"), self._zoom_100, "Ctrl+1")
        self.action_zoom_in = self._action(
            self.tr("放大"),
            lambda: self.canvas.zoom_by(1.25, QPointF(self.canvas.width() / 2, self.canvas.height() / 2)),
            "Ctrl+=",
        )
        self.action_zoom_out = self._action(
            self.tr("缩小"),
            lambda: self.canvas.zoom_by(0.8, QPointF(self.canvas.width() / 2, self.canvas.height() / 2)),
            "Ctrl+-",
        )
        self.action_analyze = self._action(
            self.tr("开始分析"), self._on_analyze_action, "F5", icon=":/icon/analyze", tooltip=self.tr("开始分析 (F5)")
        )
        self.action_cancel_analysis = self._action(self.tr("取消分析"), self.controller.cancel_analysis)
        self.action_results = self._action(
            self.tr("结果"), self.toggle_results_dock, "Ctrl+R", icon=":/icon/result", checkable=True
        )
        self.action_tasks = self._action(
            self.tr("任务中心"), self.toggle_task_center, "Ctrl+Shift+T", icon=":/icon/tasks", checkable=True
        )
        self.action_messages = self._action(
            self.tr("消息"), lambda: self._open_bottom_tab("messages"), icon=":/icon/messages"
        )
        self.action_preferences = self._action(
            self.tr("偏好设置…"), self.open_preferences, QKeySequence.StandardKey.Preferences
        )
        self.action_preferences.setMenuRole(QAction.MenuRole.PreferencesRole)
        self.action_check_updates = self._action(self.tr("检查更新…"), self.open_check_updates)
        self.action_about = self._action(self.tr("关于 QTracker"), self.open_about)
        self.action_about.setMenuRole(QAction.MenuRole.AboutRole)
        self.action_user_guide = self._action(self.tr("用户指南"), self.open_user_guide)
        self.action_third_party = self._action(self.tr("第三方许可"), self.open_third_party)
        self.action_open_logs = self._action(self.tr("打开日志目录"), self.open_logs)
        self.action_play = self._action(self.tr("播放/暂停"), self._toggle_playback, "Space")
        self.action_play.setShortcutContext(widget_ctx)
        self.action_play.setVisible(False)
        self.actions = {
            name: getattr(self, f"action_{name}")
            for name in [
                "open_video",
                "open_project",
                "close_project",
                "save",
                "save_as",
                "export",
                "exit",
                "undo",
                "redo",
                "delete",
                "delete_tracks",
                "select_all",
                "deselect",
                "tool_select",
                "tool_pan",
                "tool_add",
                "tool_roi",
                "tool_measure",
                "tool_sample",
                "zoom_fit",
                "zoom_100",
                "zoom_in",
                "zoom_out",
                "analyze",
                "cancel_analysis",
                "results",
                "tasks",
                "messages",
                "preferences",
                "check_updates",
                "about",
                "play",
            ]
        }

    def _build_menus(self) -> None:
        bar = self.menuBar()
        self.menu_file = bar.addMenu(self.tr("文件"))
        for act in (
            self.action_open_video,
            self.action_open_project,
            self.action_close_project,
            None,
            self.action_save,
            self.action_save_as,
            None,
            self.action_export,
            None,
            self.action_preferences,
            None,
            self.action_exit,
        ):
            self.menu_file.addAction(act) if act is not None else self.menu_file.addSeparator()
        self.menu_edit = bar.addMenu(self.tr("编辑"))
        for act in (
            self.action_undo,
            self.action_redo,
            None,
            self.action_delete,
            self.action_delete_tracks,
            None,
            self.action_select_all,
            self.action_deselect,
        ):
            self.menu_edit.addAction(act) if act is not None else self.menu_edit.addSeparator()
        self.menu_view = bar.addMenu(self.tr("视图"))
        for act in (
            self.action_tool_select,
            self.action_tool_pan,
            self.action_tool_add,
            self.action_tool_roi,
            self.action_tool_measure,
            self.action_tool_sample,
            None,
            self.action_zoom_fit,
            self.action_zoom_100,
            self.action_zoom_in,
            self.action_zoom_out,
            None,
            self.action_results,
            self.action_tasks,
            self.action_messages,
        ):
            self.menu_view.addAction(act) if act is not None else self.menu_view.addSeparator()
        self.menu_operations = bar.addMenu(self.tr("操作"))
        for act in (
            self.action_analyze,
            self.action_cancel_analysis,
            self.action_export,
        ):
            self.menu_operations.addAction(act)
        self.menu_help = bar.addMenu(self.tr("帮助"))
        for act in (
            self.action_user_guide,
            self.action_open_logs,
            self.action_third_party,
            None,
            self.action_check_updates,
            self.action_about,
        ):
            self.menu_help.addAction(act) if act is not None else self.menu_help.addSeparator()

    def _build_toolbar(self) -> None:
        self.toolbar = QToolBar(self.tr("工具栏"), self)
        self.toolbar.setObjectName("main_toolbar")
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.toolbar)
        self.toolbar.addAction(self.action_open_video)
        self.toolbar.addAction(self.action_open_project)
        self.toolbar.addAction(self.action_close_project)
        self.toolbar.addAction(self.action_save)
        self.toolbar.addSeparator()
        self.toolbar.addAction(self.action_undo)
        self.toolbar.addAction(self.action_redo)
        self.toolbar.addSeparator()
        for act in (
            self.action_tool_select,
            self.action_tool_pan,
            self.action_tool_add,
            self.action_tool_roi,
            self.action_tool_measure,
            self.action_tool_sample,
        ):
            self.toolbar.addAction(act)
        self.toolbar.addSeparator()
        self.toolbar.addAction(self.action_analyze)
        self.toolbar.addAction(self.action_export)
        self.toolbar.addAction(self.action_tasks)

    def _build_status_bar(self) -> None:
        self.status_message_label = QLabel(self.tr("就绪"), self)
        self.coord_label = QLabel("", self)
        self.unit_label = QLabel(self.tr("未校准"), self)
        self.task_summary_widget = QWidget(self)
        ts_layout = QHBoxLayout(self.task_summary_widget)
        ts_layout.setContentsMargins(4, 0, 4, 0)
        self.task_summary_label = QLabel("", self.task_summary_widget)
        self.task_progress = QProgressBar(self.task_summary_widget)
        self.task_progress.setRange(0, 100)
        self.task_progress.setFixedWidth(90)
        self.task_progress.setFixedHeight(14)
        self.task_progress.setTextVisible(False)
        self.task_cancel_button = QPushButton(self.tr("取消"), self.task_summary_widget)
        self.task_cancel_button.setFixedHeight(18)
        self.task_center_button = QPushButton(self.tr("任务"), self.task_summary_widget)
        self.task_center_button.setFixedHeight(18)
        ts_layout.addWidget(self.task_summary_label)
        ts_layout.addWidget(self.task_progress)
        ts_layout.addWidget(self.task_cancel_button)
        ts_layout.addWidget(self.task_center_button)
        self.task_summary_widget.setVisible(False)
        status = self.statusBar()
        status.addWidget(self.status_message_label, 1)
        status.addPermanentWidget(self.coord_label)
        status.addPermanentWidget(self.unit_label)
        status.addPermanentWidget(self.task_summary_widget)
        self.task_cancel_button.clicked.connect(self._cancel_summary_task)
        self.task_center_button.clicked.connect(self.toggle_task_center)
        self._update_task_summary()

    def _build_docks(self) -> None:
        self.results_dock = ResultsDock(self)
        self.task_center = TaskCenter(self.task_manager, self)
        self.message_panel = MessagePanel(self)
        self.bottom_tool_window.add_tab("results", self.tr("结果"), self.results_dock)
        self.bottom_tool_window.add_tab("tasks", self.tr("任务"), self.task_center)
        self.bottom_tool_window.add_tab("messages", self.tr("消息"), self.message_panel)
        self.bottom_tool_window.set_active_tab("results")
        self.task_center.sig_close_requested.connect(self._hide_bottom_tool_window)
        self.toast_widget = ToastWidget(self)
        self.toast_widget.hide()
        self.toast_widget.sig_layout_changed.connect(self._position_toast_widget)

    def _build_playback(self) -> None:
        self.playback = PlaybackController(
            self.frame_provider,
            lambda: self.controller.timebase,
            self._playback_range,
            self,
        )
        self.playback_controller = self.playback
        self.playback.set_speed(1.0)

    def _apply_settings_state(self) -> None:
        settings = self.app_settings
        self.parameter_panel.set_auto_preview(bool(getattr(settings, "auto_preview", True)))
        self.parameter_panel.set_panel_mode(getattr(settings, "parameter_panel_mode", "simple"))
        if getattr(settings, "window_geometry", None):
            with contextlib.suppress(Exception):
                self.restoreGeometry(QByteArray.fromBase64(settings.window_geometry.encode("ascii")))
        if getattr(settings, "window_state", None):
            with contextlib.suppress(Exception):
                self.restoreState(QByteArray.fromBase64(settings.window_state.encode("ascii")))
        self._apply_workspace_layout(getattr(settings, "workspace_layout", None) or {})

    # ----- signal wiring -------------------------------------------------
    def _connect_signals(self) -> None:
        c = self.controller
        c.sig_document_changed.connect(self._on_document_changed)
        c.sig_dirty_changed.connect(self._update_dirty_ui)
        c.sig_tracks_changed.connect(self._on_tracks_changed)
        c.sig_frame_changed.connect(self._on_frame_changed)
        c.sig_selection_changed.connect(self._on_selection_changed)
        c.sig_filter_changed.connect(self._on_filter_changed_from_controller)
        c.sig_display_changed.connect(self._on_display_changed)
        c.sig_calibration_changed.connect(self._on_calibration_changed)
        c.sig_params_changed.connect(self._on_params_changed)
        c.sig_frame_range_changed.connect(self._on_frame_range_changed)
        c.sig_roi_changed.connect(self._on_roi_changed)
        c.sig_undo_state_changed.connect(self._on_undo_state_changed)
        c.sig_busy_changed.connect(self._on_busy_changed)
        c.sig_toast.connect(self._on_toast)
        c.sig_error.connect(self._on_error)
        c.sig_meta_changed.connect(self._on_meta_changed)
        c.sig_frame_ready.connect(self._on_frame_ready)
        c.sig_frame_failed.connect(self._on_frame_failed)
        c.sig_preview_ready.connect(self._on_preview_ready)
        c.sig_preview_failed.connect(self._on_preview_failed)
        c.sig_preview_cleared.connect(self._on_preview_cleared)
        c.sig_preview_busy.connect(self._on_preview_busy)
        c.sig_metrics_updated.connect(self._on_metrics_updated)
        c.sig_motion_updated.connect(self._on_motion_updated)
        c.sig_metrics_calculating_changed.connect(self._on_metrics_calculating)
        c.sig_analysis_state_changed.connect(self._on_analysis_state_changed)
        c.sig_analysis_finished.connect(self._on_analysis_finished)
        c.sig_export_finished.connect(self._on_export_finished)
        c.sig_autotune_state_changed.connect(self._on_autotune_state_changed)
        c.sig_autotune_finished.connect(self._on_autotune_finished)
        c.sig_autotune_failed.connect(self._on_autotune_failed)
        c.sig_autotune_undone.connect(self._on_autotune_undone)
        c.metrics_controller.sig_metrics_stale.connect(self._on_metrics_stale)
        c.source_locate_handler = self._handle_source_locate

        # canvas
        self.canvas.sig_selection_changed.connect(self._on_canvas_selection)
        self.canvas.sig_move_requested.connect(self._on_canvas_move)
        self.canvas.sig_frame_image_clicked_add.connect(self._on_canvas_add)
        self.canvas.sig_roi_changed.connect(self._on_canvas_roi_changed)
        self.canvas.sig_measure_finished.connect(self._on_canvas_measure_finished)
        self.canvas.sig_context_action.connect(self._on_context_action)
        self.canvas.sig_cursor_moved.connect(self._on_cursor_moved)
        self.canvas.sig_sample_picked.connect(self._on_canvas_sample_picked)
        self.canvas.sig_sample_boxes_cleared.connect(self._on_canvas_sample_boxes_cleared)
        self.canvas.sig_sample_pick_cancelled.connect(self._on_sample_pick_cancelled)
        self.canvas.installEventFilter(self)

        # panels
        self.particle_list.sig_selection_changed.connect(self.controller.set_selection)
        self.particle_list.sig_filter_changed.connect(self._on_particle_filter_changed)
        self.particle_list.sig_context_action.connect(self._on_context_action)
        self.particle_list.sig_track_activated.connect(lambda tid: self.controller.set_selection([tid]))
        self.particle_list.table_view.installEventFilter(self)
        self.parameter_panel.sig_params_changed.connect(self._on_panel_params_changed)
        self.parameter_panel.sig_roi_requested.connect(self._on_roi_tool_requested)
        self.parameter_panel.sig_roi_clear_requested.connect(lambda kind: self.controller.set_analysis_roi(None))
        self.parameter_panel.sig_analysis_requested.connect(self._on_analyze_action)
        self.parameter_panel.sig_cancel_requested.connect(self.controller.cancel_analysis)
        self.parameter_panel.sig_preview_toggled.connect(self._on_preview_toggled)
        self.parameter_panel.sig_autotune_requested.connect(self._on_autotune_requested)
        self.parameter_panel.sig_sample_pick_requested.connect(self._on_sample_pick_requested)
        self.parameter_panel.sig_undo_autotune_requested.connect(self._on_undo_autotune_requested)
        self.parameter_panel.sig_panel_mode_changed.connect(self._on_panel_mode_changed)
        self.parameter_panel.sig_info.connect(lambda msg: self._on_toast("info", msg))
        self.parameter_panel.sig_toast.connect(self._on_toast)
        self.parameter_panel.display_panel.sig_display_changed.connect(self.controller.set_display)
        self.parameter_panel.calibration_panel.sig_calibration_changed.connect(self.controller.set_calibration)
        self.parameter_panel.calibration_panel.sig_measure_requested.connect(self._start_measure_tool)
        self.parameter_panel.sig_error.connect(lambda msg: self._set_status(msg))

        # timeline / playback
        self.timeline.sig_frame_requested.connect(self.controller.set_frame)
        self.timeline.sig_play_toggled.connect(self._toggle_playback)
        self.timeline.sig_speed_changed.connect(self._on_speed_changed)
        self.timeline.sig_loop_mode_changed.connect(self._on_loop_mode_changed)
        self.timeline.sig_slider_pressed.connect(self.playback.pause)
        self.timeline.sig_range_changed.connect(self._on_timeline_range_changed)
        self.timeline.sig_set_start_requested.connect(self._set_current_frame_as_range_start)
        self.timeline.sig_set_end_requested.connect(self._set_current_frame_as_range_end)
        self.playback.sig_frame_changed.connect(self.controller.set_current_frame_from_playback)
        self.playback.sig_playing_changed.connect(self.timeline.set_playing)

        # results
        self.results_dock.sig_export_requested.connect(self._on_results_export_requested)
        self.results_dock.sig_track_activated.connect(self._on_results_track_activated)
        self.results_dock.calibration_button.clicked.connect(lambda: self.parameter_panel.tabs.setCurrentIndex(2))
        # welcome
        self.welcome_page.sig_open_video.connect(self.open_video_dialog)
        self.welcome_page.sig_open_project.connect(self.open_project_dialog)
        self.welcome_page.sig_open_sample.connect(self._open_sample_video)
        self.welcome_page.sig_open_recent.connect(self._open_recent)
        self.welcome_page.sig_recover.connect(self._recover_autosave)
        self.welcome_page.sig_discard_recovery.connect(self._discard_recovery)
        # task manager status
        self.task_manager.sig_task_added.connect(self._on_task_signal)
        self.task_manager.sig_task_updated.connect(self._on_task_signal)
        self.task_manager.sig_task_finished.connect(self._on_task_signal)

    # ----- helpers / state sync -----------------------------------------
    def _make_thumbnail_png(self) -> bytes | None:
        image = self.canvas.image()
        if image is None or image.isNull():
            return None
        try:
            scaled = image.scaled(
                320, 180, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
            byte_array = QByteArray()
            buffer = QBuffer(byte_array)
            buffer.open(QIODevice.OpenModeFlag.WriteOnly)
            scaled.save(buffer, "PNG")
            buffer.close()
            return bytes(byte_array)
        except Exception:
            return None

    def _playback_range(self) -> FrameRange | None:
        doc = self.controller.document
        if doc is None:
            return None
        count = doc.data.source_meta.frame_count
        if not count or count <= 0:
            return None
        if doc.data.frame_range is not None:
            try:
                return doc.data.frame_range.clamp(int(count))
            except Exception:
                return None
        return None

    def _analysis_range(self) -> FrameRange | None:
        return self._playback_range()

    def _set_current_frame_as_range_start(self) -> None:
        doc = self.controller.document
        if doc is None or self.controller.is_read_only:
            return
        count = int(doc.data.source_meta.frame_count or 0)
        if count <= 0:
            return
        frame = max(0, min(int(self.controller.current_frame), count - 1))
        old = doc.data.frame_range
        old_end = old.end if old is not None else count
        end = min(count, max(old_end, frame + 1))
        start = frame
        if start == 0 and end >= count:
            self.controller.set_frame_range(None)
        else:
            self.controller.set_frame_range(FrameRange(start, end))

    def _set_current_frame_as_range_end(self) -> None:
        doc = self.controller.document
        if doc is None or self.controller.is_read_only:
            return
        count = int(doc.data.source_meta.frame_count or 0)
        if count <= 0:
            return
        frame = max(0, min(int(self.controller.current_frame), count - 1))
        old = doc.data.frame_range
        old_start = old.start if old is not None else 0
        start = min(old_start, frame)
        end = frame + 1
        if start == 0 and end >= count:
            self.controller.set_frame_range(None)
        else:
            self.controller.set_frame_range(FrameRange(start, end))

    def _cycle_loop_mode(self) -> None:
        order = (LoopMode.OFF, LoopMode.ALL, LoopMode.SELECTED)
        current = self.playback.loop_mode
        index = order.index(current) if current in order else 0
        for offset in range(1, len(order) + 1):
            mode = order[(index + offset) % len(order)]
            if mode == LoopMode.SELECTED and self._analysis_range() is None:
                continue
            self.timeline.set_loop_mode(mode)
            self.playback.set_loop_mode(mode)
            return

    def _set_status(self, text: str, timeout_ms: int = 4000) -> None:
        self.status_message_label.setText(text)
        if timeout_ms > 0:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self._restore_status)
            timer.timeout.connect(timer.deleteLater)
            timer.start(timeout_ms)

    def _restore_status(self) -> None:
        if self.controller.is_analyzing:
            self.status_message_label.setText(self.tr("正在分析…"))
        elif self.task_manager.active():
            self.status_message_label.setText(self.tr("后台任务运行中…"))
        else:
            self.status_message_label.setText(self.tr("就绪"))

    def _on_toast(self, level: str, message: str) -> None:
        if hasattr(self, "message_panel"):
            self.message_panel.add_message(level, message)
        if hasattr(self, "bottom_tool_window"):
            visible_messages = (
                self.bottom_tool_window.isVisible()
                and not self.bottom_tool_window.is_collapsed()
                and self.bottom_tool_window.active_tab() == "messages"
            )
            if not visible_messages:
                self._unread_messages += 1
                self.bottom_tool_window.set_tab_badge("messages", self._unread_messages)
        self.toast_widget.show_toast(level, message)
        self._position_toast_widget()
        self.toast_widget.show()
        self.toast_widget.raise_()
        self.status_message_label.setText(message)

    def _position_toast_widget(self) -> None:
        # Keep notifications pinned to the bottom-right corner of the whole
        # window, overlaying the bottom tool window when it is expanded.
        width = max(1, self.toast_widget.width())
        height = max(1, self.toast_widget.height())
        self.toast_widget.move(
            max(10, self.width() - width - 20),
            max(10, self.height() - height - 42),
        )

    def _on_error(self, title: str, message: str) -> None:
        logger.error("%s: %s", title, message)
        self.status_message_label.setText(f"{title}：{message}")
        log_dir_label = self.tr("日志目录")
        detail = f"{message}\n\n{log_dir_label}：{app_paths.logs_dir()}"
        QMessageBox.warning(self, title, detail)

    def _on_busy_changed(self, busy: bool) -> None:
        if busy:
            self._overlay.setGeometry(self.centralWidget().rect())
            self._overlay.show_overlay(self.tr("正在保存项目…"))
        else:
            self._overlay.hide_overlay()

    def _on_task_signal(self, _snapshot) -> None:
        self._update_task_summary()

    def _update_task_summary(self) -> None:
        active = self.task_manager.active()
        visible_kinds = {"analysis", "export_video", "export_data", "index", "autosave"}
        shown = [t for t in active if t.kind in visible_kinds]
        if not shown:
            self.task_summary_widget.setVisible(False)
            self._task_summary_task_id = None
            self._restore_status()
            return
        latest = shown[-1]
        self._task_summary_task_id = latest.id
        self.task_summary_widget.setVisible(True)
        prefix = f"{latest.title}"
        if len(shown) > 1:
            prefix += self.tr("（{n} 个任务）").format(n=len(shown))
        self.task_summary_label.setText(prefix)
        progress = latest.progress if latest.progress is not None else 0.0
        self.task_progress.setValue(int(max(0.0, min(1.0, progress)) * 100))
        self.task_progress.setVisible(latest.kind != "index" or latest.progress is not None)
        self.status_message_label.setText(latest.message or latest.title)

    def _cancel_summary_task(self) -> None:
        tid = self._task_summary_task_id
        if tid:
            self.task_manager.cancel(tid)
        if self.controller.analysis_task_id:
            self.controller.cancel_analysis()

    # ----- title / actions ----------------------------------------------
    def _update_dirty_ui(self, *_args) -> None:
        self._update_title()
        self._update_actions()

    def _update_title(self, *_args) -> None:
        doc = self.controller.document
        if doc is None:
            self.setWindowTitle("QTracker")
            return
        if doc.path is not None:
            name = doc.path.name
        elif doc.data.source_path is not None:
            name = Path(doc.data.source_path).name
        else:
            name = self.tr("未命名项目")
        if self.controller.dirty:
            name += "*"
        if self.controller.is_read_only:
            name += self.tr(" [只读]")
        self.setWindowTitle(f"{name} — QTracker")

    def _update_actions(self, *_args) -> None:
        c = self.controller
        doc = c.document
        has_doc = doc is not None
        editable = has_doc and not c.is_read_only
        not_analyzing = not c.is_analyzing
        selection_count = len(c.selection)
        self.action_close_project.setEnabled(has_doc)
        self.action_save.setEnabled(has_doc and c.dirty)
        self.action_save_as.setEnabled(has_doc)
        self.action_export.setEnabled(editable and c.meta_ready)
        self.action_undo.setEnabled(has_doc and not c.is_read_only and not c.is_analyzing and c.can_undo)
        self.action_redo.setEnabled(has_doc and not c.is_read_only and not c.is_analyzing and c.can_redo)
        self.action_delete.setEnabled(editable and not_analyzing and selection_count > 0)
        self.action_delete_tracks.setEnabled(editable and not_analyzing and selection_count > 0)
        self.action_select_all.setEnabled(editable)
        self.action_deselect.setEnabled(editable and selection_count > 0)
        for act in (
            self.action_tool_select,
            self.action_tool_pan,
            self.action_tool_add,
            self.action_tool_roi,
            self.action_tool_measure,
            self.action_tool_sample,
        ):
            act.setEnabled(editable and not c.is_analyzing)
        self.action_tool_pan.setEnabled(has_doc)
        self.action_tool_sample.setEnabled(editable and not c.is_analyzing and not c.is_autotuning)
        self.action_zoom_fit.setEnabled(has_doc)
        self.action_zoom_100.setEnabled(has_doc)
        self.action_zoom_in.setEnabled(has_doc)
        self.action_zoom_out.setEnabled(has_doc)
        self.action_analyze.setEnabled(editable and c.meta_ready and (c.is_analyzing or not_analyzing))
        self.action_analyze.setText(self.tr("取消分析") if c.is_analyzing else self.tr("开始分析"))
        self.action_cancel_analysis.setEnabled(c.is_analyzing)
        self.action_results.setEnabled(has_doc)
        self.action_tasks.setEnabled(has_doc)
        self.action_messages.setEnabled(has_doc)
        self.parameter_panel.set_smart_available(
            editable and c.meta_ready and not c.is_analyzing and not c.is_autotuning
        )
        self.parameter_panel.set_autotune_undo_available(has_doc and c.can_undo_autotune)
        self.selection_count_label.setText(self.tr("已选 {n} 个").format(n=selection_count))
        self.unit_label.setText(
            self.tr("比例尺 {v:.4g} px/µm").format(v=doc.data.calibration.px_per_um)
            if has_doc and doc.data.calibration.px_per_um
            else self.tr("未校准")
        )

    def _on_undo_state_changed(self, *_args) -> None:
        self._update_actions()

    def _on_analysis_state_changed(self, running: bool) -> None:
        self._update_actions()
        self.parameter_panel.set_analysis_running(running)
        if running:
            self.status_message_label.setText(self.tr("正在分析…"))

    def _on_export_finished(self, _kind: str, _result) -> None:
        self._update_actions()

    # ----- document / video flow ----------------------------------------
    def _on_document_changed(self) -> None:
        doc = self.controller.document
        self.playback.pause()
        self.canvas.clear_preview_result()
        self._sample_boxes = []
        self._tool_before_sample = None
        self.canvas.set_sample_boxes([])
        self.parameter_panel.clear_autotune_result()
        self.parameter_panel.clear_preset_selection()
        self.parameter_panel.set_autotune_running(False)
        if doc is None:
            self.stack.setCurrentIndex(0)
            if self.canvas.current_tool() == CanvasTool.SAMPLE_PICK:
                self.canvas.set_tool(CanvasTool.SELECT)
            self.parameter_panel.set_sample_pick_checked(False)
            self.canvas.set_image(None)
            self.canvas.set_display_list(None)
            self.particle_list.set_track_set(None)
            self.particle_list.set_selection(())
            self.results_dock.set_metrics(None)
            self.timeline.set_frame_count(0)
            self.timeline.clear_analyzed_range()
            self.parameter_panel.set_analysis_running(False)
            self.parameter_panel.set_params(AnalysisParams())
            self._refresh_welcome()
            self._update_title()
            self._update_actions()
            return
        self.stack.setCurrentIndex(1)
        QTimer.singleShot(0, self._apply_current_tool_layout)
        self.parameter_panel.set_analysis_running(self.controller.is_analyzing)
        self.particle_list.filter_edit.blockSignals(True)
        self.particle_list.filter_edit.clear()
        self.particle_list.filter_edit.blockSignals(False)
        self.particle_list.filter_hint.setText("")
        meta = doc.data.source_meta
        self.canvas.set_frame_size(meta.width, meta.height)
        self.canvas.set_image(None)
        self.canvas.set_display_list(self.controller.display_list())
        self.canvas.set_overlay_state(rois={"analysis": doc.data.analysis_roi, "export": doc.data.export_roi})
        self.canvas.clear_measure()
        self.canvas.set_selection(self.controller.selection)
        if not self.controller.is_read_only:
            self.canvas._fit_mode = True
            self.canvas.fit_to_window()
        self.timeline.set_frame_count(self.controller.frame_count)
        self.timeline.set_current_frame(self.controller.current_frame)
        self.timeline.set_frame_range(doc.data.frame_range)
        self._sync_playback_loop_mode()
        self.timeline.set_current_frame(self.controller.current_frame)
        self.parameter_panel.set_meta(meta)
        self.parameter_panel.set_params(
            doc.data.params,
            analysis_roi=doc.data.analysis_roi,
        )
        self.parameter_panel.set_analysis_roi(doc.data.analysis_roi)
        self.parameter_panel.display_panel.set_display(doc.data.display)
        self.parameter_panel.display_panel.set_calibration(doc.data.calibration)
        self.parameter_panel.calibration_panel.set_meta(meta, self.controller.timebase)
        self.parameter_panel.calibration_panel.set_calibration(doc.data.calibration)
        self.particle_list.set_track_set(doc.data.tracks, metrics=self.controller.metrics_controller.metrics)
        self.particle_list.set_particle_colors(doc.data.display.particle_colors)
        self.particle_list.set_selection(self.controller.selection)
        self.results_dock.set_metrics(self.controller.metrics_controller.metrics)
        self.results_dock.set_motion_stats(self.controller.metrics_controller.motion_stats)
        self.results_dock.set_calibration_state(doc.data.calibration.px_per_um is not None)
        self.results_dock.set_selection(self.controller.selection)
        self.results_dock.set_filter_ids(self.controller.filter_ids)
        self.next_particle_id_spin.setValue(self.controller.next_particle_id())
        self.playback.sync_frame(self.controller.current_frame)
        self._sync_canvas_tool_options()
        self._update_title()
        self._update_actions()
        self._update_analysis_range()
        self._set_status(
            self.tr("已打开：{p}").format(p=doc.data.source_path or doc.path or doc.data.source_meta.width)
        )

    def _refresh_welcome(self) -> None:
        settings = self.app_settings
        self.welcome_page.set_recent_entries(settings.recent_projects, settings.recent_videos)
        recoveries = self.controller.scan_recovery_files()
        self.welcome_page.set_recoveries(recoveries)

    def _confirm_close_project(self) -> bool:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(self.tr("关闭项目"))
        box.setText(self.tr("确定要关闭当前项目并返回首页吗？"))
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        box.setButtonText(QMessageBox.StandardButton.Yes, self.tr("关闭项目"))
        box.setButtonText(QMessageBox.StandardButton.No, self.tr("取消"))
        return box.exec() == QMessageBox.StandardButton.Yes

    def close_project(self) -> None:
        if self.controller.document is None:
            return
        if not self._confirm_close_project():
            return
        if not self.controller.maybe_save():
            return
        self.controller.close_document()
        self._set_status(self.tr("已关闭项目"))

    def open_path(self, path: str | Path) -> bool:
        path = Path(path)
        if not path.is_file():
            self._on_error(self.tr("打开失败"), self.tr("文件不存在：{p}").format(p=path))
            return False
        if not self.controller.maybe_save():
            return False
        if path.suffix.lower() == ".qtrk":
            ok = self.controller.open_project(path)
        else:
            ok = self.controller.open_video(path)
            if ok:
                self.parameter_panel.set_current_preset_slug(getattr(self.app_settings, "default_preset", "default"))
        if ok:
            self._set_status(self.tr("已打开：{p}").format(p=path.name))
        return bool(ok)

    def open_video_dialog(self) -> None:
        if not self.controller.maybe_save():
            return
        start_dir = getattr(self.app_settings, "last_open_dir", None) or str(Path.cwd())
        path, _ = QFileDialog.getOpenFileName(self, self.tr("打开视频"), start_dir, VIDEO_FILTER)
        if not path:
            return
        self.app_settings.last_open_dir = str(Path(path).parent)
        if self.controller.open_video(path):
            self.parameter_panel.set_current_preset_slug(getattr(self.app_settings, "default_preset", "default"))
            self._set_status(self.tr("已打开视频：{p}").format(p=Path(path).name))
            self._persist_settings()

    def open_project_dialog(self) -> None:
        if not self.controller.maybe_save():
            return
        start_dir = getattr(self.app_settings, "last_open_dir", None) or str(Path.cwd())
        path, _ = QFileDialog.getOpenFileName(self, self.tr("打开项目"), start_dir, PROJECT_FILTER)
        if not path:
            return
        self.app_settings.last_open_dir = str(Path(path).parent)
        if self.controller.open_project(path):
            self._set_status(self.tr("已打开项目：{p}").format(p=Path(path).name))
            self._persist_settings()

    def _open_sample_video(self) -> None:
        sample = app_paths.bundled_sample_video()
        if sample is None:
            self._on_toast("info", self.tr("当前构建未包含示例视频"))
            return
        self.open_path(sample)

    def _open_recent(self, kind: str, path: str) -> None:
        if not self.controller.maybe_save():
            return
        if kind == "project":
            self.controller.open_project(path)
        else:
            if self.controller.open_video(path):
                self.parameter_panel.set_current_preset_slug(getattr(self.app_settings, "default_preset", "default"))

    def _recover_autosave(self, path: str) -> None:
        if not self.controller.maybe_save():
            return
        info = next(
            (item for item in self.controller.scan_recovery_files() if str(item.path) == str(path)),
            None,
        )
        if info is not None and info.project_path:
            self.controller.recover_autosave(info.path, info.project_path)
        else:
            self.controller.open_project(path)

    def _discard_recovery(self, path: str) -> None:
        self.controller.discard_recovery(path)
        self._refresh_welcome()

    def save_document(self) -> None:
        if self.controller.save():
            self._persist_settings()

    def save_document_as(self) -> None:
        if self.controller.save_as(None):
            self._persist_settings()

    def _persist_settings(self) -> None:
        if hasattr(self.controller, "_save_app_settings"):
            self.controller._save_app_settings()

    def _handle_source_locate(self, loaded) -> tuple[str, Path | None] | None:
        from PySide6.QtWidgets import QDialog as _QDialog

        dialog = SourceLocateDialog(loaded, self)
        if dialog.exec() == _QDialog.DialogCode.Accepted:
            return dialog.result_action()
        return ("cancel", None)

    # ----- frame / metadata / display sync ------------------------------
    def _on_meta_changed(self) -> None:
        doc = self.controller.document
        if doc is None:
            return
        self.timeline.set_frame_count(self.controller.frame_count)
        self.timeline.set_current_frame(self.controller.current_frame)
        self.parameter_panel.set_meta(doc.data.source_meta)
        self.parameter_panel.calibration_panel.set_meta(doc.data.source_meta, self.controller.timebase)
        self.timeline.set_frame_range(doc.data.frame_range)
        self._sync_playback_loop_mode()
        self._update_actions()
        self._update_analysis_range()

    def _on_frame_changed(self, frame: int) -> None:
        self.timeline.set_current_frame(frame)
        if not self.playback.playing:
            self.playback.sync_frame(frame)
        self.canvas.set_display_list(self.controller.display_list())
        self._update_actions()

    def _on_frame_ready(self, index: int, generation: int, rgb) -> None:
        if self.controller.document is None:
            return
        array = np.ascontiguousarray(rgb)
        if array.ndim != 3 or array.shape[2] < 3:
            return
        rgb_array = np.ascontiguousarray(array[:, :, :3])
        h, w = rgb_array.shape[:2]
        image = QImage(rgb_array.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()
        self.canvas.set_image(image, frame_index=int(index))
        self.canvas.set_display_list(self.controller.display_list())

    def _on_frame_failed(self, index: int, generation: int, message: str) -> None:
        self.playback.pause()
        self.canvas.set_image(None)
        self._on_toast("error", self.tr("帧 {f} 加载失败：{m}").format(f=index + 1, m=message))

    def _on_tracks_changed(self) -> None:
        doc = self.controller.document
        if doc is None:
            return
        metrics = self.controller.metrics_controller.metrics
        self.particle_list.set_track_set(doc.data.tracks, metrics=metrics)
        self.particle_list.set_selection(self.controller.selection)
        self.canvas.set_display_list(self.controller.display_list())
        self.canvas.set_overlay_state(rois={"analysis": doc.data.analysis_roi, "export": doc.data.export_roi})
        self.next_particle_id_spin.setValue(self.controller.next_particle_id())
        self._sync_canvas_tool_options()
        self._update_analysis_range()
        self._update_actions()
        self._update_title()

    def _update_analysis_range(self) -> None:
        doc = self.controller.document
        if doc is None or len(doc.data.tracks) == 0:
            self.timeline.clear_analyzed_range()
            return
        frames = [int(f) for track in doc.data.tracks for f in track.frames]
        if frames:
            self.timeline.set_analyzed_range(min(frames), max(frames))
        else:
            self.timeline.clear_analyzed_range()

    def _on_selection_changed(self, ids) -> None:
        self.canvas.set_selection(ids)
        self.canvas.set_display_list(self.controller.display_list())
        self.particle_list.set_selection(ids)
        self.results_dock.set_selection(ids)
        self._update_actions()

    def _on_filter_changed_from_controller(self, ids) -> None:
        # Keep particle list filter UI and canvas filter consistent without
        # rewriting text while the user is typing an expression.
        self.canvas.set_display_list(self.controller.display_list())
        self.results_dock.set_filter_ids(ids)
        edit = self.particle_list.filter_edit
        from_panel_typing = getattr(self.particle_list, "_emitting_filter_signal", False)
        if ids is not None:
            if not from_panel_typing:
                text = " ".join(str(i) for i in sorted(ids))
                if edit.text().strip() != text:
                    edit.blockSignals(True)
                    edit.setText(text)
                    edit.blockSignals(False)
            self.particle_list.filter_hint.setText("")
            self.particle_list.set_filter_ids(ids)
        else:
            if not from_panel_typing:
                if edit.text().strip():
                    edit.blockSignals(True)
                    edit.clear()
                    edit.blockSignals(False)
                self.particle_list.filter_hint.setText("")
            self.particle_list.set_filter_ids(None)

    def _on_particle_filter_changed(self, ids) -> None:
        self.controller.set_filter_ids(ids)

    def _on_display_changed(self) -> None:
        doc = self.controller.document
        if doc is None:
            return
        self.canvas.set_display_list(self.controller.display_list())
        self.parameter_panel.display_panel.set_display(doc.data.display)
        self.particle_list.set_particle_colors(doc.data.display.particle_colors)
        self.results_dock.chart_widget.set_particle_colors(doc.data.display.particle_colors)

    def _on_calibration_changed(self) -> None:
        doc = self.controller.document
        if doc is None:
            return
        self.canvas.set_display_list(self.controller.display_list())
        self.parameter_panel.calibration_panel.set_meta(doc.data.source_meta, self.controller.timebase)
        self.parameter_panel.calibration_panel.set_calibration(doc.data.calibration)
        self.parameter_panel.display_panel.set_calibration(doc.data.calibration)
        self.results_dock.set_calibration_state(doc.data.calibration.px_per_um is not None)
        self._update_actions()

    def _on_params_changed(self) -> None:
        doc = self.controller.document
        if doc is None:
            return
        try:
            panel_params = self.parameter_panel.params()
        except Exception:
            panel_params = None
        if panel_params != doc.data.params:
            self.parameter_panel.set_params(
                doc.data.params,
                analysis_roi=doc.data.analysis_roi,
            )
            self.parameter_panel.set_analysis_roi(doc.data.analysis_roi)

    def _on_timeline_range_changed(self, frame_range) -> None:
        if self.controller.is_read_only:
            return
        self.controller.set_frame_range(frame_range)

    def _sync_playback_loop_mode(self, *, notify_fallback: bool = False) -> None:
        timeline_mode = self.timeline.loop_mode
        previous = self.playback.loop_mode
        if previous == timeline_mode:
            return
        self.playback.set_loop_mode(timeline_mode)
        if notify_fallback and previous == LoopMode.SELECTED and timeline_mode == LoopMode.OFF:
            self._set_status(self.tr("帧范围已清空，所选部分循环已关闭"))

    def _on_frame_range_changed(self) -> None:
        doc = self.controller.document
        if doc is None:
            return
        self.timeline.set_frame_range(doc.data.frame_range)
        self._sync_playback_loop_mode(notify_fallback=True)
        self.playback.sync_loop_range()
        if self._range_has_outside_observations(doc):
            self._set_status(self.tr("帧范围已修改，当前轨迹为旧范围结果，建议重新分析"))
        self._update_actions()

    def _range_has_outside_observations(self, doc) -> bool:
        frame_range = doc.data.frame_range
        if frame_range is None or len(doc.data.tracks) == 0:
            return False
        for track in doc.data.tracks:
            if len(track) and (int(track.frames[0]) < frame_range.start or int(track.frames[-1]) >= frame_range.end):
                return True
        return False

    def _on_roi_changed(self) -> None:
        doc = self.controller.document
        if doc is None:
            return
        self.canvas.set_overlay_state(rois={"analysis": doc.data.analysis_roi, "export": doc.data.export_roi})
        self.parameter_panel.set_analysis_roi(doc.data.analysis_roi)
        self._update_actions()

    def _on_panel_params_changed(self, params) -> None:
        self.controller.set_params(params)

    def _on_preview_toggled(self, enabled: bool) -> None:
        self.app_settings.auto_preview = bool(enabled)
        self._persist_settings()
        if enabled:
            self.controller.request_preview()
        else:
            self.controller.preview_controller.cancel()

    def _on_roi_tool_requested(self, kind: str) -> None:
        idx = self.roi_kind_combo.findData(kind)
        if idx >= 0:
            self.roi_kind_combo.setCurrentIndex(idx)
        self._set_tool(CanvasTool.ROI)

    def _start_measure_tool(self) -> None:
        self._previous_tool_before_measure = self.canvas.current_tool()
        self._set_tool(CanvasTool.MEASURE)

    def _clear_current_roi(self) -> None:
        kind = self.roi_kind_combo.currentData() or "export"
        if kind == "analysis":
            self.controller.set_analysis_roi(None)
        else:
            self.controller.set_export_roi(None)

    # ----- preview / metrics / analysis ---------------------------------
    def _on_preview_ready(self, preview) -> None:
        try:
            detections = preview.detections
            points = list(zip(detections.xs.tolist(), detections.ys.tolist(), strict=False))
            roi = preview.roi
            self.canvas.set_preview_result(preview.mask, roi, points)
            count = len(points)
            self.parameter_panel.set_preview_status(
                self.tr("预览：{n} 个 · {duration}").format(
                    n=count, duration=format_duration_compact(preview.elapsed_ms)
                )
            )
            self.parameter_panel.set_diagnostic_hints(getattr(preview, "diagnostics", []) or [])
        except Exception as exc:
            logger.warning("显示预览失败: %s", exc)
            self.parameter_panel.set_preview_status(self.tr("预览失败：{e}").format(e=exc))

    def _on_preview_failed(self, message: str) -> None:
        self.parameter_panel.set_preview_status(self.tr("预览失败：{m}").format(m=message))

    def _on_preview_cleared(self) -> None:
        self.canvas.clear_preview_result()
        self.parameter_panel.set_preview_status(self.tr("预览：未生成"))

    def _on_preview_busy(self, busy: bool) -> None:
        if busy:
            self.parameter_panel.set_preview_status(self.tr("预览：计算中…"))

    # ----- intelligent auto-tuning / sample picking ----------------------
    def _on_autotune_requested(self) -> None:
        if self.controller.document is None:
            self._on_toast("info", self.tr("请先打开视频或项目"))
            return
        if self.controller.is_read_only:
            self._on_toast("warning", self.tr("只读模式下无法自动调参"))
            return
        self._sample_boxes = []
        self.canvas.set_sample_boxes([])
        if not self.controller.request_autotune():
            self.parameter_panel.set_autotune_running(False)
            self._update_actions()

    def _on_sample_pick_requested(self) -> None:
        if self.controller.document is None or self.controller.is_read_only:
            self.parameter_panel.set_sample_pick_checked(False)
            self._on_toast("info", self.tr("请先打开可用视频再进行粒子样本拾取"))
            return
        if self.canvas.current_tool() == CanvasTool.SAMPLE_PICK:
            self._exit_sample_pick(cancel_pending=True)
            return
        self._set_tool(CanvasTool.SAMPLE_PICK)

    def _on_undo_autotune_requested(self) -> None:
        if not self.controller.undo_autotune():
            self._on_toast("info", self.tr("没有可撤销的智能推荐参数"))
        self._update_actions()

    def _on_panel_mode_changed(self, mode: str) -> None:
        self.app_settings.parameter_panel_mode = "expert" if mode == "expert" else "simple"
        self._persist_settings()

    def _clear_sample_boxes(self) -> None:
        self._sample_boxes = []
        self.canvas.set_sample_boxes([])
        if self.controller.is_autotuning:
            self.controller.cancel_autotune()
        self._set_status(self.tr("已清除样本拾取"))

    def _on_canvas_sample_picked(self, box, is_positive: bool) -> None:
        if self.controller.document is None or self.controller.is_read_only:
            return
        self._sample_boxes.append(box)
        if len(self._sample_boxes) > 8:
            self._sample_boxes = self._sample_boxes[-8:]
        self.canvas.set_sample_boxes(self._sample_boxes)
        kind = self.tr("目标粒子") if is_positive else self.tr("背景/噪点")
        self._set_status(self.tr("已选取样本（{kind}），正在反推参数…").format(kind=kind))
        if not self.controller.request_autotune(samples=tuple(self._sample_boxes)):
            self.parameter_panel.set_autotune_running(False)

    def _on_canvas_sample_boxes_cleared(self) -> None:
        self._sample_boxes = []
        self.parameter_panel.set_autotune_running(False)

    def _on_sample_pick_cancelled(self) -> None:
        self._exit_sample_pick(cancel_pending=True)

    def _exit_sample_pick(self, *, cancel_pending: bool = False) -> None:
        if self.canvas.current_tool() != CanvasTool.SAMPLE_PICK:
            self._sample_boxes = []
            self.canvas.set_sample_boxes([])
            self.parameter_panel.set_sample_pick_checked(False)
            return
        if cancel_pending and self.controller.is_autotuning:
            self.controller.cancel_autotune()
        target = self._tool_before_sample
        self._tool_before_sample = None
        self._sample_boxes = []
        self.canvas.set_sample_boxes([])
        if target is None or target == CanvasTool.SAMPLE_PICK:
            target = CanvasTool.SELECT
        self._set_tool(target)
        self._set_status(self.tr("已退出粒子拾取"))

    def _on_autotune_state_changed(self, running: bool) -> None:
        self.parameter_panel.set_autotune_running(bool(running))
        self._update_actions()

    def _on_autotune_finished(self, result) -> None:
        self.parameter_panel.set_autotune_running(False)
        if result is not None:
            self.parameter_panel.set_autotune_result(result)
            self._set_status(result.summary)
        self._update_actions()

    def _on_autotune_failed(self, message: str) -> None:
        self.parameter_panel.set_autotune_running(False)
        if message:
            self._on_toast("error", self.tr("智能调参失败：{m}").format(m=message))
        self._update_actions()

    def _on_autotune_undone(self) -> None:
        self.parameter_panel.set_autotune_running(False)
        self.parameter_panel.clear_autotune_result()
        doc = self.controller.document
        if doc is not None:
            self.parameter_panel.set_params(
                doc.data.params,
                analysis_roi=doc.data.analysis_roi,
            )
        self._update_actions()

    def _on_metrics_updated(self, metrics) -> None:
        doc = self.controller.document
        self.particle_list.set_metrics(metrics)
        self.results_dock.set_metrics(metrics)
        motion = self.controller.metrics_controller.motion_stats
        self.results_dock.set_motion_stats(motion)
        self.results_dock.set_selection(self.controller.selection)
        self.results_dock.set_filter_ids(self.controller.filter_ids)
        if doc is not None:
            self.results_dock.set_calibration_state(doc.data.calibration.px_per_um is not None)

    def _on_motion_updated(self, motion) -> None:
        self.results_dock.set_motion_stats(motion)

    def _on_metrics_calculating(self, calculating: bool) -> None:
        self.results_dock.set_calculating(calculating)

    def _on_metrics_stale(self, _metrics) -> None:
        self.results_dock.set_stale(True)

    def _on_analyze_action(self) -> None:
        if self.controller.is_analyzing:
            self.controller.cancel_analysis()
            return
        if not self.controller.document:
            return
        if not self.controller.start_analysis():
            self._update_actions()

    def _on_analysis_finished(self, success: bool, message: str) -> None:
        self._update_actions()
        if success:
            if not self._results_user_closed:
                self._open_bottom_tab("results")
            self._update_analysis_range()

    def _on_bottom_tab_changed(self, tab_id: str) -> None:
        if tab_id == "messages":
            self._unread_messages = 0
            self.bottom_tool_window.set_tab_badge("messages", 0)
        self._update_bottom_action_states()

    def _on_bottom_collapsed_changed(self, collapsed: bool) -> None:
        self._apply_bottom_splitter_sizes(bool(collapsed))
        self._update_bottom_action_states()

    def _apply_bottom_splitter_sizes(self, collapsed: bool) -> None:
        bottom = self.bottom_tool_window
        header = bottom.header_height()
        sizes = self.main_v_splitter.sizes()
        total = max(1, sum(sizes) if sizes and sum(sizes) > 0 else self.editor_page.height())
        if collapsed:
            if not self._applying_workspace_layout and len(sizes) >= 2 and sizes[1] > header + 20:
                self._bottom_expanded_height = max(120, int(sizes[1]))
            self.main_v_splitter.setSizes([max(1, total - header), header])
        else:
            target = max(
                header + 90,
                min(self._bottom_expanded_height, max(header + 90, total - 160)),
            )
            self.main_v_splitter.setSizes([max(1, total - target), target])

    def _apply_current_tool_layout(self) -> None:
        left_visible = self.left_window.isVisible()
        right_visible = self.right_window.isVisible()
        total = max(1, self.splitter.width())
        left = self._left_tool_width if left_visible else 0
        right = self._right_tool_width if right_visible else 0
        available = total - left - right
        if available < 300:
            deficit = 300 - available
            if right_visible and right > 242:
                take = min(right - 242, deficit)
                right -= take
                deficit -= take
            if deficit > 0 and left_visible and left > 180:
                take = min(left - 180, deficit)
                left -= take
                deficit -= take
        self.splitter.setSizes([left, max(200, total - left - right), right])
        self._apply_bottom_splitter_sizes(self.bottom_tool_window.is_collapsed())

    def _update_bottom_action_states(self) -> None:
        if not hasattr(self, "action_results"):
            return
        bottom = self.bottom_tool_window
        results_open = bottom.isVisible() and not bottom.is_collapsed() and bottom.active_tab() == "results"
        tasks_open = bottom.isVisible() and not bottom.is_collapsed() and bottom.active_tab() == "tasks"
        self.action_results.blockSignals(True)
        self.action_results.setChecked(results_open)
        self.action_results.blockSignals(False)
        if self.action_tasks.isCheckable():
            self.action_tasks.blockSignals(True)
            self.action_tasks.setChecked(tasks_open)
            self.action_tasks.blockSignals(False)

    def _open_bottom_tab(self, tab_id: str) -> None:
        bottom = self.bottom_tool_window
        bottom.setVisible(True)
        if bottom.active_tab() != tab_id:
            bottom.set_active_tab(tab_id)
        if bottom.is_collapsed():
            self._set_bottom_collapsed(False)
        self._update_bottom_action_states()

    def _set_bottom_collapsed(self, collapsed: bool) -> None:
        bottom = self.bottom_tool_window
        if bottom.is_collapsed() == bool(collapsed):
            self._apply_bottom_splitter_sizes(bool(collapsed))
        else:
            bottom.set_collapsed(bool(collapsed))
        self._update_bottom_action_states()

    def _hide_bottom_tool_window(self) -> None:
        self.bottom_tool_window.setVisible(False)
        self._results_user_closed = True
        self._update_bottom_action_states()

    def _on_results_track_activated(self, tid: int) -> None:
        self.controller.set_selection([tid])

    def toggle_results_dock(self) -> None:
        bottom = self.bottom_tool_window
        results_open = bottom.isVisible() and not bottom.is_collapsed() and bottom.active_tab() == "results"
        if results_open:
            self._results_user_closed = True
            self._set_bottom_collapsed(True)
        else:
            self._results_user_closed = False
            self._open_bottom_tab("results")

    def toggle_task_center(self) -> None:
        bottom = self.bottom_tool_window
        tasks_open = bottom.isVisible() and not bottom.is_collapsed() and bottom.active_tab() == "tasks"
        if tasks_open:
            self._set_bottom_collapsed(True)
        else:
            self._open_bottom_tab("tasks")
            self.task_center.refresh()

    # ----- tool window layout helpers -----------------------------------
    def _set_side_tool_visible(self, side: str, visible: bool, *, persist: bool = True) -> None:
        frame = self.left_window if side == "left" else self.right_window
        strip = self.left_strip if side == "left" else self.right_strip
        visible = bool(visible)
        if visible == frame.isVisible():
            strip.blockSignals(True)
            strip.setChecked(False)
            strip.blockSignals(False)
            strip.setVisible(not visible)
            return
        sizes = self.splitter.sizes()
        if len(sizes) == 3:
            if self.left_window.isVisible():
                self._left_tool_width = max(140, int(sizes[0]))
            if self.right_window.isVisible():
                self._right_tool_width = max(200, int(sizes[2]))
        frame.setVisible(visible)
        strip.blockSignals(True)
        strip.setChecked(False)
        strip.blockSignals(False)
        strip.setVisible(not visible)
        left_visible = self.left_window.isVisible()
        right_visible = self.right_window.isVisible()
        total = max(1, self.splitter.width())
        left = self._left_tool_width if left_visible else 0
        right = self._right_tool_width if right_visible else 0
        center = max(200, total - left - right)
        self.splitter.setSizes([left, center, right])

    def _apply_workspace_layout(self, layout: dict) -> None:
        self._applying_workspace_layout = True
        try:
            self._apply_workspace_layout_impl(layout)
        finally:
            self._applying_workspace_layout = False

    def _apply_workspace_layout_impl(self, layout: dict) -> None:
        try:
            self._left_tool_width = max(140, int(layout.get("left_width", 260)))
            self._right_tool_width = max(200, int(layout.get("right_width", 280)))
            self._bottom_expanded_height = max(120, int(layout.get("bottom_height", 200)))
        except (TypeError, ValueError):
            pass
        left_visible = bool(layout.get("left_visible", True))
        right_visible = bool(layout.get("right_visible", True))
        self.left_window.setVisible(left_visible)
        self.left_strip.blockSignals(True)
        self.left_strip.setChecked(False)
        self.left_strip.blockSignals(False)
        self.left_strip.setVisible(not left_visible)
        self.right_window.setVisible(right_visible)
        self.right_strip.blockSignals(True)
        self.right_strip.setChecked(False)
        self.right_strip.blockSignals(False)
        self.right_strip.setVisible(not right_visible)
        tab_id = str(layout.get("bottom_tab", "results"))
        if tab_id in self.bottom_tool_window.tab_ids():
            self.bottom_tool_window.set_active_tab(tab_id)
        bottom_visible = bool(layout.get("bottom_visible", True))
        self.bottom_tool_window.setVisible(bottom_visible)
        self._set_bottom_collapsed(bool(layout.get("bottom_collapsed", True)))
        total = max(1, self.splitter.width())
        left = self._left_tool_width if self.left_window.isVisible() else 0
        right = self._right_tool_width if self.right_window.isVisible() else 0
        self.splitter.setSizes([left, max(200, total - left - right), right])
        self._update_bottom_action_states()

    def _capture_workspace_layout(self) -> dict:
        sizes = self.main_v_splitter.sizes()
        bottom_height = self._bottom_expanded_height
        if (
            len(sizes) >= 2
            and not self.bottom_tool_window.is_collapsed()
            and sizes[1] > self.bottom_tool_window.header_height() + 20
        ):
            bottom_height = int(sizes[1])
        return {
            "left_visible": bool(self.left_window.isVisible()),
            "right_visible": bool(self.right_window.isVisible()),
            "left_width": int(self._left_tool_width),
            "right_width": int(self._right_tool_width),
            "bottom_visible": bool(self.bottom_tool_window.isVisible()),
            "bottom_collapsed": bool(self.bottom_tool_window.is_collapsed()),
            "bottom_tab": self.bottom_tool_window.active_tab() or "results",
            "bottom_height": int(bottom_height),
        }

    # ----- export --------------------------------------------------------
    def open_export_wizard(self, initial_scope_ids=None, initial_type=None) -> None:
        # QAction.triggered 会附带 checked(bool)，避免被误当作初始范围。
        if isinstance(initial_scope_ids, bool):
            initial_scope_ids = None
        if isinstance(initial_type, bool):
            initial_type = None
        if self.controller.document is None:
            self._on_toast("info", self.tr("请先打开视频或项目"))
            return
        wizard = ExportWizard(
            self.controller,
            self,
            initial_type=initial_type,
            initial_scope_ids=initial_scope_ids,
            filter_ids=self.controller.filter_ids,
        )
        wizard.sig_export_submitted.connect(
            lambda kind: self._on_toast("info", self.tr("已提交{kind}导出任务").format(kind=kind))
        )
        wizard.exec()

    def export_video(self) -> None:
        self.open_export_wizard()

    def _on_results_export_requested(self, scope_ids) -> None:
        default_fmt = getattr(self.app_settings.export_defaults, "data_format", "csv")
        self.open_export_wizard(initial_scope_ids=scope_ids, initial_type=default_fmt)

    # ----- canvas / tools ------------------------------------------------
    def _set_tool(self, tool: CanvasTool) -> None:
        if (
            tool not in (CanvasTool.SELECT, CanvasTool.PAN)
            and self.controller.document is not None
            and (self.controller.is_read_only or self.controller.is_analyzing)
        ):
            self.parameter_panel.set_sample_pick_checked(self.canvas.current_tool() == CanvasTool.SAMPLE_PICK)
            return
        previous = self.canvas.current_tool()
        if tool == CanvasTool.SAMPLE_PICK and previous == CanvasTool.SAMPLE_PICK:
            self._exit_sample_pick(cancel_pending=True)
            return
        if previous == CanvasTool.SAMPLE_PICK and tool != CanvasTool.SAMPLE_PICK:
            self._tool_before_sample = None
            self._sample_boxes = []
            self.canvas.set_sample_boxes([])
        if tool == CanvasTool.SAMPLE_PICK and previous != CanvasTool.SAMPLE_PICK:
            self._tool_before_sample = previous
            self._sample_boxes = []
            self.canvas.set_sample_boxes([])
        self.canvas.set_tool(tool)
        self.parameter_panel.set_sample_pick_checked(tool == CanvasTool.SAMPLE_PICK)
        self.action_tool_select.setChecked(tool == CanvasTool.SELECT)
        self.action_tool_pan.setChecked(tool == CanvasTool.PAN)
        self.action_tool_add.setChecked(tool == CanvasTool.ADD)
        self.action_tool_roi.setChecked(tool == CanvasTool.ROI)
        self.action_tool_measure.setChecked(tool == CanvasTool.MEASURE)
        self.action_tool_sample.setChecked(tool == CanvasTool.SAMPLE_PICK)
        page = {
            CanvasTool.SELECT: 0,
            CanvasTool.ADD: 1,
            CanvasTool.ROI: 2,
            CanvasTool.MEASURE: 3,
            CanvasTool.SAMPLE_PICK: 4,
            CanvasTool.PAN: 5,
        }.get(tool, 0)
        self.tool_options_stack.setCurrentIndex(page)
        texts = {
            CanvasTool.SELECT: self.tr("选择：点击选择粒子，拖拽框选或移动"),
            CanvasTool.ADD: self.tr("添加粒子：点击图像放置，编号可在右侧修改"),
            CanvasTool.ROI: self.tr("ROI：拖拽创建，拖动/手柄调整，Esc 或右键清除"),
            CanvasTool.MEASURE: self.tr("测距：在图像上拖拽测量已知长度"),
            CanvasTool.SAMPLE_PICK: self.tr("拾取样本：点击或框选 1~3 个目标粒子（Alt+点击标记噪点/背景）"),
            CanvasTool.PAN: self.tr("手型移动：按住左键拖动画面，滚轮缩放"),
        }
        self.tool_status_label.setText(texts.get(tool, ""))
        self.tool_status_label.setToolTip(texts.get(tool, ""))
        self._sync_canvas_tool_options()
        self.canvas.setFocus()

    def _sync_canvas_tool_options(self, *_args) -> None:
        self.canvas.set_tool_options(
            next_particle_id=int(self.next_particle_id_spin.value()),
            roi_kind=self.roi_kind_combo.currentData() or "export",
        )

    def _on_tool_changed_external(self, tool: CanvasTool) -> None:
        self._set_tool(tool)

    def _on_canvas_selection(self, ids) -> None:
        self.controller.set_selection(ids)

    def _on_canvas_move(self, delta_by_id: dict) -> None:
        self.controller.move_selected(self.controller.current_frame, delta_by_id)

    def _on_canvas_add(self, x: float, y: float) -> None:
        track_id = int(self.next_particle_id_spin.value())
        new_id = self.controller.add_observation(self.controller.current_frame, x, y, track_id)
        if new_id is not None:
            existing = set(self.controller.document.data.tracks.ids()) if self.controller.document else set()
            next_id = max(track_id + 1, self.controller.next_particle_id())
            while next_id in existing:
                next_id += 1
            self.next_particle_id_spin.setValue(next_id)
            self._sync_canvas_tool_options()
            self._set_status(self.tr("已添加粒子 {id}").format(id=new_id))

    def _on_canvas_roi_changed(self, kind: str, roi, finished: bool) -> None:
        if kind == "analysis":
            self.controller.set_analysis_roi(roi)
        else:
            self.controller.set_export_roi(roi)
        self.canvas.set_overlay_state(
            rois={
                "analysis": self.controller.document.data.analysis_roi if self.controller.document else None,
                "export": self.controller.document.data.export_roi if self.controller.document else None,
            }
        )

    def _on_canvas_measure_finished(self, x1: float, y1: float, x2: float, y2: float) -> None:
        length_px = math.hypot(x2 - x1, y2 - y1)
        if length_px <= 0:
            return
        value, ok = QInputDialog.getDouble(
            self, self.tr("测距校准比例尺"), self.tr("实际长度 (µm)："), 1.0, 1e-6, 1e9, 4
        )
        if not ok or value <= 0:
            if self._previous_tool_before_measure is not None:
                self._set_tool(self._previous_tool_before_measure)
            return
        px_per_um = length_px / value
        current = self.controller.document.data.calibration if self.controller.document else Calibration()
        self.controller.set_calibration(
            Calibration(px_per_um=px_per_um, fps_override=current.fps_override, note=current.note)
        )
        self._set_status(self.tr("比例尺已更新：{v:.4f} px/µm").format(v=px_per_um))
        if self._previous_tool_before_measure is not None:
            self._set_tool(self._previous_tool_before_measure)
            self._previous_tool_before_measure = None

    def _on_cursor_moved(self, x: float, y: float, in_image: bool) -> None:
        doc = self.controller.document
        if not in_image:
            self.coord_label.setText("")
            return
        scale = doc.data.calibration.px_per_um if doc is not None else None
        if scale:
            self.coord_label.setText(f"{x:.1f}, {y:.1f} px  ({x / scale:.2f}, {y / scale:.2f}) µm")
        else:
            self.coord_label.setText(f"{x:.2f}, {y:.2f} px")

    def _confirm_delete(self, title: str, text: str) -> bool:
        answer = QMessageBox.question(
            self,
            title,
            text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _delete_selected_observations(self) -> None:
        doc = self.controller.document
        if doc is None or not self.controller.selection:
            return
        frame = int(self.controller.current_frame)
        tracks = doc.data.tracks
        affected = [
            tid
            for tid in self.controller.selection
            if tracks.get(tid) is not None and tracks.get(tid).index_of(frame) is not None
        ]
        if not affected:
            return
        if not self._confirm_delete(
            self.tr("确认删除观测"),
            self.tr("确定要删除当前帧所选粒子的 {n} 个观测吗？\n\n删除后可以使用撤销恢复。").format(n=len(affected)),
        ):
            return
        self.controller.delete_selected_observations(frame)

    def _delete_selected_tracks(self) -> None:
        doc = self.controller.document
        if doc is None or not self.controller.selection:
            return
        tracks = doc.data.tracks
        affected = [tid for tid in self.controller.selection if tracks.get(tid) is not None]
        if not affected:
            return
        if not self._confirm_delete(
            self.tr("确认删除轨迹"),
            self.tr("确定要删除所选的 {n} 条轨迹吗？\n\n将同时删除这些轨迹的全部观测，删除后可以使用撤销恢复。").format(
                n=len(affected)
            ),
        ):
            return
        self.controller.delete_selected_tracks()

    def select_all_visible(self) -> None:
        doc = self.controller.document
        if doc is None:
            return
        ids = self.controller.display_list()
        from qtracker.core.render import DrawPoint

        if ids is None:
            return
        visible = {p.track_id for p in ids.primitives if isinstance(p, DrawPoint)}
        self.controller.set_selection(visible)

    def clear_selection(self) -> None:
        self.controller.set_selection(frozenset())

    def _zoom_100(self) -> None:
        self.canvas.set_zoom(1.0, QPointF(self.canvas.width() / 2.0, self.canvas.height() / 2.0))

    def _zoom_to_selection(self) -> None:
        doc = self.controller.document
        if doc is None:
            return
        dl = self.controller.display_list()
        if dl is None:
            return
        from qtracker.core.render import DrawPoint

        selected = set(self.controller.selection)
        points = [(p.x, p.y) for p in dl.primitives if isinstance(p, DrawPoint) and p.track_id in selected]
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
        self.canvas._update_fit_overlay()

    def _on_context_action(self, action: str, payload: dict) -> None:
        c = self.controller
        doc = c.document
        if doc is None:
            return
        if action == "cancel_sample_pick":
            self._exit_sample_pick(cancel_pending=True)
            return
        selection = frozenset(payload.get("selection", c.selection) or ())
        hit_id = payload.get("track_id")
        current = c.current_frame
        if action == "delete_observations":
            ids = set(selection)
            if not ids and hit_id is not None:
                ids = {int(hit_id)}
            if ids:
                c.set_selection(ids)
                self._delete_selected_observations()
        elif action == "delete_tracks":
            ids = set(selection)
            if not ids and hit_id is not None:
                ids = {int(hit_id)}
            if ids:
                c.set_selection(ids)
                self._delete_selected_tracks()
        elif action == "merge_selected":
            c.merge_selected()
        elif action == "split_track":
            tid = hit_id if hit_id is not None else (next(iter(selection)) if len(selection) == 1 else None)
            if tid is not None:
                c.split_track(int(tid), current)
        elif action == "relabel_track":
            tid = hit_id if hit_id is not None else (next(iter(selection)) if len(selection) == 1 else None)
            if tid is not None:
                new_id, ok = QInputDialog.getInt(
                    self, self.tr("重命名/改编号"), self.tr("新粒子编号"), c.next_particle_id(), 1, 2_147_483_647, 1
                )
                if ok:
                    c.relabel_track(int(tid), int(new_id))
        elif action == "interpolate_gap":
            tid = hit_id if hit_id is not None else (next(iter(selection)) if len(selection) == 1 else None)
            if tid is not None:
                track = doc.data.tracks.get(int(tid))
                if track is None:
                    return
                before = [int(f) for f in track.frames.tolist() if int(f) < current]
                after = [int(f) for f in track.frames.tolist() if int(f) >= current]
                if before and after:
                    c.interpolate_gap(int(tid), max(before), min(after))
                else:
                    self._on_toast("info", self.tr("当前帧两侧缺少观测，无法补齐缺口"))
        elif action == "zoom_to_selection":
            if selection:
                c.set_selection(selection)
            self._zoom_to_selection()
        elif action == "add_with_id":
            x, y = payload.get("image_pos", (0.0, 0.0))
            new_id, ok = QInputDialog.getInt(
                self, self.tr("添加粒子"), self.tr("粒子编号"), c.next_particle_id(), 1, 2_147_483_647, 1
            )
            if ok:
                c.add_observation(current, x, y, int(new_id))
        elif action == "add_observation_at":
            x, y = payload.get("image_pos", (0.0, 0.0))
            c.add_observation(current, x, y, int(self.next_particle_id_spin.value()))
        elif action == "toggle_track_visibility":
            tid = hit_id if hit_id is not None else (next(iter(selection)) if len(selection) == 1 else None)
            if tid is not None:
                all_ids = set(doc.data.tracks.ids())
                cur = c.filter_ids
                if cur is None:
                    new_filter = frozenset(all_ids - {int(tid)})
                elif int(tid) in cur:
                    new_filter = cur - {int(tid)}
                else:
                    new_filter = cur | {int(tid)}
                if new_filter == frozenset(all_ids):
                    new_filter = None
                c.set_filter_ids(new_filter)
        elif action == "clear_roi":
            kind = payload.get("roi_kind", self.roi_kind_combo.currentData() or "export")
            if kind == "analysis":
                c.set_analysis_roi(None)
            else:
                c.set_export_roi(None)
        elif action == "clear_measure":
            self.canvas.clear_measure()
        self._update_actions()

    # ----- playback / timeline ------------------------------------------
    def _toggle_playback(self) -> None:
        doc = self.controller.document
        if doc is None or self.controller.is_read_only:
            return
        if self.playback.playing:
            self.playback.pause()
            return
        if self.controller.frame_count <= 0:
            return
        self.playback.play()

    def _on_speed_changed(self, speed: float) -> None:
        with contextlib.suppress(ValueError):
            self.playback.set_speed(float(speed))

    def _on_loop_mode_changed(self, mode) -> None:
        self.playback.set_loop_mode(mode)

    def _step_frame(self, delta: int) -> None:
        doc = self.controller.document
        if doc is None:
            return
        count = self.controller.frame_count
        if count <= 0:
            return
        target = max(0, min(self.controller.current_frame + delta, count - 1))
        if self.controller.is_read_only:
            self.controller.set_current_frame_from_playback(target)
        else:
            self.controller.set_frame(target)

    def _go_frame(self, frame: int) -> None:
        doc = self.controller.document
        if doc is None:
            return
        count = self.controller.frame_count
        if count <= 0:
            return
        target = max(0, min(int(frame), count - 1))
        if self.controller.is_read_only:
            self.controller.set_current_frame_from_playback(target)
        else:
            self.controller.set_frame(target)

    # ----- event filters / shortcuts ------------------------------------
    def eventFilter(self, obj, event):  # noqa: N802
        if event.type() == event.Type.KeyPress:
            if obj is self.canvas:
                focus = QApplication.focusWidget()
                if not _is_text_input(focus) and self._handle_shortcut_key(event):
                    return True
            elif (
                obj is self.particle_list.table_view
                and event.key()
                in (
                    Qt.Key.Key_Delete,
                    Qt.Key.Key_Backspace,
                )
                and self._handle_shortcut_key(event)
            ):
                return True
        return super().eventFilter(obj, event)

    def _handle_shortcut_key(self, event) -> bool:
        key = event.key()
        mods = event.modifiers()
        ctrl = bool(mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier))
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        if key == Qt.Key.Key_Space:
            self._toggle_playback()
            return True
        if key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            if self.canvas.hasFocus() and self.canvas.current_tool() == CanvasTool.SELECT and self.canvas.selection():
                return False
            step = 10 if shift else 1
            self._step_frame(-step if key == Qt.Key.Key_Left else step)
            return True
        if key == Qt.Key.Key_Home:
            self._go_frame(0)
            return True
        if key == Qt.Key.Key_End:
            self._go_frame(max(0, self.controller.frame_count - 1))
            return True
        if key == Qt.Key.Key_BracketLeft and bool(mods & Qt.KeyboardModifier.AltModifier):
            self._set_current_frame_as_range_start()
            return True
        if key == Qt.Key.Key_BracketRight and bool(mods & Qt.KeyboardModifier.AltModifier):
            self._set_current_frame_as_range_end()
            return True
        if key == Qt.Key.Key_L and not ctrl and not (mods & Qt.KeyboardModifier.AltModifier):
            self._cycle_loop_mode()
            return True
        if key == Qt.Key.Key_V:
            self._set_tool(CanvasTool.SELECT)
            return True
        if key == Qt.Key.Key_H:
            self._set_tool(CanvasTool.PAN)
            return True
        if key == Qt.Key.Key_A:
            self._set_tool(CanvasTool.ADD)
            return True
        if key == Qt.Key.Key_R:
            self._set_tool(CanvasTool.ROI)
            return True
        if key == Qt.Key.Key_M:
            self._set_tool(CanvasTool.MEASURE)
            return True
        if key == Qt.Key.Key_P:
            self._set_tool(CanvasTool.SAMPLE_PICK)
            return True
        if key == Qt.Key.Key_F and not ctrl:
            self.canvas.fit_to_window()
            return True
        if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            if ctrl:
                self._delete_selected_tracks()
            else:
                self._delete_selected_observations()
            return True
        return False

    def keyPressEvent(self, event) -> None:  # noqa: N802
        focus = QApplication.focusWidget()
        if not _is_text_input(focus) and self._handle_shortcut_key(event):
            event.accept()
            return
        super().keyPressEvent(event)

    # ----- welcome / recent / recovery ----------------------------------
    def _refresh_welcome_if_visible(self) -> None:
        if self.stack.currentIndex() == 0:
            self._refresh_welcome()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._refresh_welcome_if_visible()

    # ----- preferences / about / dialogs --------------------------------
    def open_preferences(self) -> None:
        from qtracker.core.config import list_presets

        dialog = PreferencesDialog(self)
        try:
            presets = list_presets(app_paths.presets_dir(), app_paths.bundled_presets_dir())
        except Exception:
            presets = []
        dialog.load_settings(self.app_settings, presets)
        if dialog.exec():
            new_settings = dialog.build_settings()
            self.controller.reload_app_settings(new_settings)
            self.app_settings = new_settings
            self._persist_settings()
            app = QApplication.instance()
            if app is not None:
                apply_theme(app, new_settings.theme)
                install_system_theme_watcher(app, new_settings.theme)
            self.parameter_panel.set_auto_preview(bool(new_settings.auto_preview))
            self._set_status(self.tr("偏好设置已保存"))

    def open_check_updates(self) -> None:
        dialog = UpdateDialog(parent=self)
        dialog.exec()
        archive = dialog.pending_install_path()
        if archive is None:
            return
        self._apply_downloaded_update(archive)

    def start_startup_update_check(self) -> None:
        """Check for updates in the background when enabled in Preferences."""
        if not bool(getattr(self.app_settings, "auto_check_updates", False)):
            return
        self._startup_update_seq += 1
        seq = self._startup_update_seq
        self._startup_update_timer.start()
        threading.Thread(
            target=self._run_startup_update_check,
            args=(seq,),
            daemon=True,
            name="qtracker-startup-update-check",
        ).start()

    def _run_startup_update_check(self, seq: int) -> None:
        try:
            info = update_core.check_for_update(
                current_version=__version__,
                cache_path=app_paths.updates_dir() / "update_cache.json",
                force=True,
            )
        except Exception as exc:  # noqa: BLE001 - background check must not interrupt startup
            logger.info("启动时检查更新失败: %s", exc)
            self._startup_update_queue.put((seq, None))
            return
        self._startup_update_queue.put((seq, info))

    def _poll_startup_update(self) -> None:
        while True:
            try:
                seq, info = self._startup_update_queue.get_nowait()
            except queue.Empty:
                break
            if seq != self._startup_update_seq:
                continue
            self._startup_update_timer.stop()
            if info is not None and info.has_update:
                self._show_startup_update_dialog(info)
            return

    def _show_startup_update_dialog(self, info: update_core.UpdateInfo) -> None:
        dialog = UpdateDialog(parent=self, initial_info=info)
        dialog.exec()
        archive = dialog.pending_install_path()
        if archive is not None:
            self._apply_downloaded_update(archive)

    def _apply_downloaded_update(self, archive_path: Path) -> None:
        from qtracker.update_install import launch_update_install

        if not self.controller.maybe_save():
            return
        try:
            scheduled = launch_update_install(archive_path)
        except Exception:
            logger.exception("启动更新安装失败")
            QMessageBox.critical(
                self,
                self.tr("自动更新"),
                self.tr("无法启动更新安装，请稍后重试，或前往发布页手动下载。"),
            )
            return
        if not scheduled:
            QMessageBox.information(
                self,
                self.tr("自动更新"),
                self.tr("已打开安装镜像，请按提示完成更新。"),
            )
            return
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def open_about(self) -> None:
        dialog = AboutDialog(self)
        dialog.exec()

    def open_user_guide(self) -> None:
        path = app_paths.user_guide_path()
        if path is None:
            QMessageBox.information(self, self.tr("用户指南"), self.tr("未找到用户指南文件"))
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def open_third_party(self) -> None:
        path = app_paths.third_party_notices_path()
        if path is None:
            QMessageBox.information(self, self.tr("第三方许可"), self.tr("未找到第三方许可文件"))
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def open_logs(self) -> None:
        directory = app_paths.logs_dir()
        with contextlib.suppress(OSError):
            directory.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory)))

    # ----- drag/drop & close --------------------------------------------
    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:  # noqa: N802
        urls = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if not urls:
            return
        if len(urls) > 1:
            self._on_toast("info", self.tr("仅支持单文档，已打开第一个文件"))
        self.open_path(urls[0])
        event.acceptProposedAction()

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self.controller.maybe_save():
            event.ignore()
            return
        self._startup_update_seq += 1
        self._startup_update_timer.stop()
        try:
            self.app_settings.window_geometry = bytes(self.saveGeometry().toBase64()).decode("ascii")
            self.app_settings.window_state = bytes(self.saveState().toBase64()).decode("ascii")
            self.app_settings.workspace_layout = self._capture_workspace_layout()
            self._persist_settings()
        except Exception:
            logger.debug("保存窗口几何失败", exc_info=True)
        with contextlib.suppress(Exception):
            self.playback.shutdown()
        try:
            self.controller.shutdown()
        except Exception:
            logger.exception("关闭控制器失败")
        super().closeEvent(event)
