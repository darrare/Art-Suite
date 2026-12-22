"""Choosing which other images should get the open image's settings."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)


class BatchDialog(QDialog):
    """A tick list of the project's other images."""

    def __init__(
        self,
        source: str,
        names: list[str],
        parent: QWidget | None = None,
        may_save: bool = True,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Use these settings on other images")
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        text = QLabel(
            f"Copies the type, background, sheet, resize and border settings from "
            f"{source}. Each image keeps its own name and background colour.\n\n"
            "This replaces the ticked images' own settings and can't be undone."
        )
        text.setTextFormat(Qt.TextFormat.PlainText)
        text.setWordWrap(True)
        layout.addWidget(text)

        self.names = QListWidget()
        for name in names:
            item = QListWidgetItem(name)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.names.addItem(item)
        self.names.itemChanged.connect(self._refresh)
        layout.addWidget(self.names)

        self.save_too = QCheckBox("Also save them as assets now")
        self.save_too.setChecked(may_save)
        self.save_too.setVisible(may_save)
        self.save_too.setToolTip("You'll be asked before anything is replaced.")
        layout.addWidget(self.save_too)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Apply")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self._refresh()

    def chosen(self) -> list[str]:
        """The ticked image names."""
        items = (self.names.item(index) for index in range(self.names.count()))
        return [i.text() for i in items if i.checkState() == Qt.CheckState.Checked]

    def _refresh(self) -> None:
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(
            bool(self.chosen())
        )
