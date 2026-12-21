from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QLabel

from src.ui.about_ui import Ui_dialog_about
from src.util.app_paths import app_log_dir


class AboutDialog(QDialog):
    """
    关于窗口
    """

    def __init__(self):
        """
        分析结果对话框
        """
        super().__init__()
        self.ui = Ui_dialog_about()
        self.ui.setupUi(self)
        self.setModal(True)

        # 日志目录提示（排查问题时方便用户定位）
        self.lb_log_path = QLabel(f"日志目录：{app_log_dir()}", self)
        self.lb_log_path.setWordWrap(True)
        self.lb_log_path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.ui.verticalLayout.addWidget(self.lb_log_path)
