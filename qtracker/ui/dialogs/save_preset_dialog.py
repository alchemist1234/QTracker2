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
        self.setWindowTitle(self.tr("保存预设"))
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
        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        self.ok_button = self.button_box.button(QDialogButtonBox.StandardButton.Ok)
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)
        self.name_edit.textChanged.connect(self._update_ok_state)
        self.name_edit.returnPressed.connect(self.accept)
        self._update_ok_state()

    def _update_ok_state(self) -> None:
        if self.ok_button is not None:
            self.ok_button.setEnabled(bool(self.name_edit.text().strip()))

    def accept(self) -> None:  # noqa: N802
        if not self.name_edit.text().strip():
            self._update_ok_state()
            return
        super().accept()

    def values(self) -> tuple[str, str]:
        return self.name_edit.text().strip(), self.description_edit.toPlainText().strip()
