"""The panel that builds prompts to paste into Gemini."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.actions import ACTIONS, Action, own_action
from core.project import Project
from core.prompts import (
    BACKGROUND_CHOICES,
    PromptType,
    Wording,
    build_prompt,
    suggest_style,
    suggest_type_text,
)

TYPE_LABELS = {
    PromptType.ICON: "Icon",
    PromptType.TILE: "Tile (repeating surface)",
    PromptType.TERRAIN: "Platform pieces (side view)",
    PromptType.FRAME: "Frame (menu border)",
    PromptType.BUTTON: "Button",
    PromptType.BAR: "Bar frame (health, mana)",
    PromptType.BAR_FILL: "Bar fill (the coloured part)",
    PromptType.SPRITE: "Sprite (object or scenery)",
    PromptType.SHEET: "Sheet of 16 icons",
    PromptType.CHARACTER: "Character (start here)",
    PromptType.ANIMATION: "Character animation",
}
SUBJECT_HINTS = {
    PromptType.ICON: "a copper ore chunk",
    PromptType.TILE: "mossy cobblestone",
    PromptType.TERRAIN: "grass on top of earth and stones",
    PromptType.FRAME: "carved oak with iron corners",
    PromptType.BUTTON: "polished oak with a brass edge",
    PromptType.BAR: "dark iron with small rivets",
    PromptType.BAR_FILL: "glowing red liquid",
    PromptType.SPRITE: "a wooden treasure chest",
    PromptType.SHEET: "16 different healing and mana potions",
    PromptType.CHARACTER: "a young warrior with a red scarf and a sword",
    PromptType.ANIMATION: "a young warrior (may be left empty)",
}
ADVICE = {
    PromptType.CHARACTER: (
        "Try this until you like the character. All its animations are made from this "
        "one picture, so keep it."
    ),
    PromptType.ANIMATION: (
        "In Gemini, attach the picture of your character before sending this. Ask for "
        "one action at a time."
    ),
}


class WordingEditor(QWidget):
    """Edits one saved piece of prompt text and offers newer suggestions."""

    edited = Signal()

    def __init__(self, title: str, tip: str) -> None:
        super().__init__()
        self._wording = Wording()
        self._suggestion = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        header = QHBoxLayout()
        self._title = QLabel(title)
        self.restore_button = QPushButton("Restore suggestion")
        self.restore_button.setToolTip(
            "Replace your text with ArtSuite's suggestion. Ctrl+Z in the box "
            "brings yours back."
        )
        self.restore_button.clicked.connect(self._use_suggestion)
        header.addWidget(self._title)
        header.addStretch()
        header.addWidget(self.restore_button)
        layout.addLayout(header)

        self.text_box = QPlainTextEdit()
        self.text_box.setToolTip(tip)
        self.text_box.setMinimumHeight(110)
        self.text_box.setTabChangesFocus(True)
        self.text_box.setAcceptDrops(False)  # let dropped images reach the window
        self.text_box.textChanged.connect(self._text_changed)
        layout.addWidget(self.text_box)

        self.offer = QFrame()
        self.offer.setFrameShape(QFrame.Shape.StyledPanel)
        offer_layout = QVBoxLayout(self.offer)
        self._offer_text = QLabel()
        self._offer_text.setTextFormat(Qt.TextFormat.PlainText)
        self._offer_text.setWordWrap(True)
        offer_layout.addWidget(self._offer_text)
        row = QHBoxLayout()
        self.use_button = QPushButton("Use the new wording")
        self.use_button.clicked.connect(self._use_suggestion)
        self.keep_button = QPushButton("Keep mine")
        self.keep_button.clicked.connect(self._keep)
        row.addWidget(self.use_button)
        row.addWidget(self.keep_button)
        offer_layout.addLayout(row)
        layout.addWidget(self.offer)

    def show_wording(self, title: str, wording: Wording, suggestion: str) -> None:
        """Start editing a piece of text. Changes go straight into ``wording``."""
        self._title.setText(title)
        self._wording = wording
        self._suggestion = suggestion
        text = wording.text(suggestion)
        if self.text_box.toPlainText() != text:
            self.text_box.blockSignals(True)
            self.text_box.setPlainText(text)
            self.text_box.blockSignals(False)
        self._refresh()

    def _text_changed(self) -> None:
        self._wording.edit(self.text_box.toPlainText(), self._suggestion)
        self._refresh()
        self.edited.emit()

    def _use_suggestion(self) -> None:
        # Editing through a cursor keeps the box's own Ctrl+Z history.
        cursor = self.text_box.textCursor()
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.insertText(self._suggestion)

    def _keep(self) -> None:
        self._wording.keep(self._suggestion)
        self._refresh()
        self.edited.emit()

    def _refresh(self) -> None:
        self.restore_button.setEnabled(self._wording.is_edited)
        self._offer_text.setText(
            "The suggestion has changed since you edited this. Your text is still "
            f"in use. The new suggestion is:\n\n{self._suggestion}"
        )
        self.offer.setVisible(self._wording.has_new_suggestion(self._suggestion))


class PromptPanel(QScrollArea):
    """Picks an asset type and subject, and shows the finished prompt."""

    changed = Signal()  # something that is saved with the project was edited

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._project: Project | None = None
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMinimumWidth(380)

        content = QWidget()
        self.setWidget(content)
        layout = QVBoxLayout(content)

        self._no_project = QLabel(
            "Create or open a project from the Project menu to get suggested "
            "prompts for Gemini."
        )
        self._no_project.setWordWrap(True)
        layout.addWidget(self._no_project)

        self._body = QWidget()
        layout.addWidget(self._body, 1)
        layout.addStretch()
        body = QVBoxLayout(self._body)
        body.setContentsMargins(0, 0, 0, 0)

        form = QFormLayout()
        self.type_choice = QComboBox()
        self.type_choice.setToolTip("What kind of image you want this time.")
        for kind, label in TYPE_LABELS.items():
            self.type_choice.addItem(label, kind)
        form.addRow("Make", self.type_choice)
        self.subject = QLineEdit()
        self.subject.setToolTip("Describe just the thing itself, in a few words.")
        self.subject.setAcceptDrops(False)
        form.addRow("Subject", self.subject)
        self.action = QComboBox()
        self.action.setToolTip("What the character does in this picture.")
        for action in ACTIONS:
            self.action.addItem(action.label, action)
        self.action.addItem("Something else...", None)
        form.addRow("Action", self.action)
        self.own_action = QLineEdit()
        self.own_action.setPlaceholderText("such as: drinks a potion")
        self.own_action.setToolTip("What the character does, in a few words.")
        self.own_action.setAcceptDrops(False)
        form.addRow("It", self.own_action)
        self._form = form
        self.background = QComboBox()
        self.background.setToolTip(
            "The plain colour Gemini is asked to put behind the subject, so it can "
            "be removed later. Pick one that isn't in the subject. Transparent needs "
            "no removal, but Gemini sometimes paints a fake checkerboard instead."
        )
        for name in BACKGROUND_CHOICES:
            self.background.addItem(name.capitalize(), name)
        form.addRow("Background", self.background)
        body.addLayout(form)

        body.addWidget(QLabel("Finished prompt"))
        self.result = QPlainTextEdit()
        self.result.setReadOnly(True)
        self.result.setAcceptDrops(False)
        self.result.setMinimumHeight(230)
        self.result.setToolTip("Change it with “Edit the wording” below.")
        body.addWidget(self.result, 1)
        self.copy_button = QPushButton("Copy prompt")
        self.copy_button.clicked.connect(self._copy)
        body.addWidget(self.copy_button)
        self._advice = QLabel()
        self._advice.setWordWrap(True)
        body.addWidget(self._advice)

        body.addSpacing(12)
        self.more = QToolButton()
        self.more.setText("Edit the wording")
        self.more.setAutoRaise(True)
        self.more.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.more.setToolTip("Shows the texts that every prompt in this project uses.")
        self.more.clicked.connect(lambda: self._fold(self.type_editor.isHidden()))
        body.addWidget(self.more)
        self.type_editor = WordingEditor(
            "", "Layout rules for this kind of image. Saved with the project."
        )
        body.addWidget(self.type_editor)
        self.style_editor = WordingEditor(
            "", "The look shared by every image in this project. Saved with it."
        )
        body.addWidget(self.style_editor)

        self._copied_timer = QTimer(self)
        self._copied_timer.setSingleShot(True)
        self._copied_timer.setInterval(1500)
        self._copied_timer.timeout.connect(
            lambda: self.copy_button.setText("Copy prompt")
        )

        self.type_choice.currentIndexChanged.connect(self.refresh)
        self.subject.textChanged.connect(self._update_result)
        self.action.currentIndexChanged.connect(self.refresh)
        self.own_action.textChanged.connect(self._update_result)
        self.background.currentIndexChanged.connect(self._background_changed)
        for editor in (self.type_editor, self.style_editor):
            editor.edited.connect(self._update_result)
            editor.edited.connect(self.changed)
        self._fold(False)
        self.set_project(None)

    def _fold(self, shown: bool) -> None:
        """Show or hide the texts that are rarely edited."""
        arrow = Qt.ArrowType.DownArrow if shown else Qt.ArrowType.RightArrow
        self.more.setArrowType(arrow)
        self.type_editor.setVisible(shown)
        self.style_editor.setVisible(shown)

    def _mention_offers(self) -> None:
        """Say so on the button when there is a newer suggestion behind it."""
        editors = (self.type_editor, self.style_editor)
        waiting = any(not editor.offer.isHidden() for editor in editors)
        self.more.setText(
            "Edit the wording (there is a new suggestion)"
            if waiting
            else "Edit the wording"
        )

    def set_project(self, project: Project | None) -> None:
        """Show another project's prompts."""
        self._project = project
        self._no_project.setVisible(project is None)
        self._body.setVisible(project is not None)
        self.subject.clear()
        self.refresh()

    def refresh(self) -> None:
        """Redraw everything, such as after the project settings changed."""
        project = self._project
        if project is None:
            return
        kind: PromptType = self.type_choice.currentData()
        self.subject.setPlaceholderText(f"such as: {SUBJECT_HINTS[kind]}")
        self.background.blockSignals(True)
        self.background.setCurrentIndex(
            BACKGROUND_CHOICES.index(project.prompts.background)
        )
        self.background.blockSignals(False)
        self.background.setEnabled(kind is not PromptType.TILE)
        moves = kind is PromptType.ANIMATION
        self._form.setRowVisible(self.action, moves)
        own = moves and self.action.currentData() is None
        self._form.setRowVisible(self.own_action, own)
        self._advice.setText(ADVICE.get(kind, ""))
        self._advice.setVisible(kind in ADVICE)
        self.type_editor.show_wording(
            f"Wording for every {kind.value}",
            project.prompts.asset_types[kind.value],
            suggest_type_text(project, kind),
        )
        self.style_editor.show_wording(
            "Style wording for the whole project",
            project.prompts.style,
            suggest_style(project),
        )
        self._update_result()

    def _update_result(self) -> None:
        if self._project is None:
            return
        self._mention_offers()
        subject = self.subject.text()
        kind: PromptType = self.type_choice.currentData()
        action: Action | None = self.action.currentData()
        own = self.own_action.text().strip()
        if action is None:
            action = own_action(own or "[say what it does]")
        self.result.setPlainText(build_prompt(self._project, kind, subject, action))
        ready, missing = bool(subject.strip()), "Type a subject first."
        if kind is PromptType.ANIMATION:  # the attached picture shows the subject
            ready = self.action.currentData() is not None or bool(own)
            missing = "Say what the character does first."
        self.copy_button.setEnabled(ready)
        self.copy_button.setToolTip(
            "Copy the finished prompt, then paste it into Gemini."
            if ready
            else missing
        )

    def _background_changed(self) -> None:
        if self._project is not None:
            self._project.prompts.background = self.background.currentData()
            self._update_result()
            self.changed.emit()

    def _copy(self) -> None:
        QApplication.clipboard().setText(self.result.toPlainText())
        self.copy_button.setText("Copied")
        self._copied_timer.start()
