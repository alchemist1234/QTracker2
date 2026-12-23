"""Preferences dialog for application settings."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from qtracker.core.config import AppSettings


class PreferencesDialog(QDialog):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("偏好设置"))
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.language_combo = QComboBox(self)
        self.language_combo.addItem(self.tr("跟随系统"), "system")
        self.language_combo.addItem("简体中文", "zh_CN")
        self.language_combo.addItem("English", "en")
        form.addRow(self.tr("语言（重启后生效）"), self.language_combo)
        self.theme_combo = QComboBox(self)
        self.theme_combo.addItem(self.tr("跟随系统"), "system")
        self.theme_combo.addItem(self.tr("浅色"), "light")
        self.theme_combo.addItem(self.tr("深色"), "dark")
        form.addRow(self.tr("主题"), self.theme_combo)
        self.cache_budget_spin = QSpinBox(self)
        self.cache_budget_spin.setRange(64, 8192)
        self.cache_budget_spin.setSuffix(" MB")
        form.addRow(self.tr("帧缓存预算"), self.cache_budget_spin)
        self.auto_analyze_check = QCheckBox(self.tr("打开视频后自动开始分析"), self)
        form.addRow("", self.auto_analyze_check)
        self.auto_preview_check = QCheckBox(self.tr("参数修改后自动预览"), self)
        form.addRow("", self.auto_preview_check)
        self.auto_tune_check = QCheckBox(self.tr("打开视频后自动智能推荐参数"), self)
        form.addRow("", self.auto_tune_check)
        self.auto_update_check = QCheckBox(self.tr("启动时自动检查更新"), self)
        form.addRow("", self.auto_update_check)
        self.panel_mode_combo = QComboBox(self)
        self.panel_mode_combo.addItem(self.tr("智能简明（推荐）"), "simple")
        self.panel_mode_combo.addItem(self.tr("专业完整"), "expert")
        form.addRow(self.tr("参数面板默认模式"), self.panel_mode_combo)
        self.autosave_spin = QSpinBox(self)
        self.autosave_spin.setRange(30, 3600)
        self.autosave_spin.setSuffix(" s")
        form.addRow(self.tr("自动保存间隔"), self.autosave_spin)
        self.log_level_combo = QComboBox(self)
        for level in ("DEBUG", "INFO", "WARNING"):
            self.log_level_combo.addItem(level, level)
        form.addRow(self.tr("日志级别"), self.log_level_combo)
        self.default_preset_combo = QComboBox(self)
        self.default_preset_combo.setEditable(False)
        form.addRow(self.tr("默认预设"), self.default_preset_combo)
        layout.addLayout(form)
        self._settings: AppSettings | None = None
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, parent=self
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def load_settings(self, settings: AppSettings, presets=None) -> None:
        self._settings = settings
        self.language_combo.setCurrentIndex(max(0, self.language_combo.findData(settings.language)))
        self.theme_combo.setCurrentIndex(max(0, self.theme_combo.findData(settings.theme)))
        self.cache_budget_spin.setValue(int(settings.cache_budget_mb))
        self.auto_analyze_check.setChecked(bool(settings.auto_analyze_on_open))
        self.auto_preview_check.setChecked(bool(settings.auto_preview))
        self.auto_tune_check.setChecked(bool(getattr(settings, "auto_tune_on_open", False)))
        self.auto_update_check.setChecked(bool(getattr(settings, "auto_check_updates", False)))
        mode = getattr(settings, "parameter_panel_mode", "simple")
        self.panel_mode_combo.setCurrentIndex(max(0, self.panel_mode_combo.findData(mode)))
        self.autosave_spin.setValue(int(settings.autosave_interval_s))
        self.log_level_combo.setCurrentIndex(max(0, self.log_level_combo.findData(settings.log_level)))
        self.default_preset_combo.clear()
        if presets:
            for info in presets:
                self.default_preset_combo.addItem(info.name, info.slug)
        current = getattr(settings, "default_preset", "default")
        idx = self.default_preset_combo.findData(current)
        if idx < 0 and self.default_preset_combo.count() > 0:
            self.default_preset_combo.insertItem(0, current, current)
            idx = 0
        if idx >= 0:
            self.default_preset_combo.setCurrentIndex(idx)

    def build_settings(self) -> AppSettings:
        base = self._settings or AppSettings()
        return base.model_copy(
            update={
                "language": self.language_combo.currentData() or "system",
                "theme": self.theme_combo.currentData() or "system",
                "cache_budget_mb": int(self.cache_budget_spin.value()),
                "auto_analyze_on_open": bool(self.auto_analyze_check.isChecked()),
                "auto_preview": bool(self.auto_preview_check.isChecked()),
                "auto_tune_on_open": bool(self.auto_tune_check.isChecked()),
                "auto_check_updates": bool(self.auto_update_check.isChecked()),
                "parameter_panel_mode": self.panel_mode_combo.currentData() or "simple",
                "autosave_interval_s": int(self.autosave_spin.value()),
                "log_level": self.log_level_combo.currentData() or "INFO",
                "default_preset": self.default_preset_combo.currentData() or base.default_preset,
            }
        )

    def values(self) -> AppSettings:
        return self.build_settings()
