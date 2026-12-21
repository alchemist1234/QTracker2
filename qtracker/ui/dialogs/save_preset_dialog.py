"""Dialog for naming/saving an analysis preset."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLineEdit,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)


class SavePresetDialog(QDialog):
    def __init__(self, parent: QWidget | None = None, *, name: str = "", description: str = ""):
        super().__init__(parent)
        self.setWindowTitle(self.tr("保存为预设"))
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name_edit = QLineEdit(name, self)
        self.name_edit.setPlaceholderText(self.tr("预设名称"))
        self.description_edit = QPlainTextEdit(self)
        self.description_edit.setPlainText(description)
        self.description_edit.setMaximumHeight(80)
        form.addRow(self.tr("名称"), self.name_edit)
        form.addRow(self.tr("说明"), self.description_edit)
        layout.addLayout(form)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, parent=self
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self) -> tuple[str, str]:
        return self.name_edit.text().strip(), self.description_edit.toPlainText().strip()
