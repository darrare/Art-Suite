"""Building the prompts that the user pastes into Gemini."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.project import Project

SUBJECT_PLACEHOLDER = "[type a subject]"

# Strong colours that rarely appear in game art, so they are easy to remove.
BACKGROUND_COLOURS: dict[str, str] = {
    "magenta": "#FF00FF",
    "green": "#00FF00",
    "blue": "#0000FF",
    "cyan": "#00FFFF",
}
TRANSPARENT = "transparent"
BACKGROUND_CHOICES: tuple[str, ...] = (*BACKGROUND_COLOURS, TRANSPARENT)


class PromptType(Enum):
    """Kinds of image that Gemini can be asked for."""

    ICON = "icon"
    TILE = "tile"
    TERRAIN = "terrain"
    FRAME = "frame"
    BUTTON = "button"
    BAR = "bar"
    BAR_FILL = "bar_fill"
    SPRITE = "sprite"
    SHEET = "sheet"


@dataclass
class Wording:
    """One editable piece of prompt text.

    Until it is edited it follows the app's suggestion. Once edited it is never
    replaced automatically; ``based_on`` remembers the suggestion it was edited
    from, so a newer one can be offered instead.
    """

    custom: str | None = None
    based_on: str | None = None

    @property
    def is_edited(self) -> bool:
        """Whether the user's own wording is in use."""
        return self.custom is not None

    def text(self, suggestion: str) -> str:
        """The wording to use, given the current suggestion."""
        return suggestion if self.custom is None else self.custom

    def edit(self, text: str, suggestion: str) -> None:
        """Store the user's wording. Matching the suggestion undoes the edit."""
        if text == suggestion:
            self.restore()
            return
        if self.custom is None:
            self.based_on = suggestion
        self.custom = text

    def restore(self) -> None:
        """Go back to following the suggestion."""
        self.custom = None
        self.based_on = None

    def has_new_suggestion(self, suggestion: str) -> bool:
        """Whether the suggestion has changed since the text was edited."""
        return self.is_edited and self.based_on != suggestion

    def keep(self, suggestion: str) -> None:
        """Keep the user's wording and stop offering this suggestion."""
        if self.is_edited:
            self.based_on = suggestion


def suggest_style(project: Project) -> str:
    """Suggested style text, shared by every asset in the project."""
    if project.is_pixel_art:
        unit = project.base_unit
        parts = [
            f"Pixel art, as if drawn on a {unit}x{unit} grid: large, evenly sized "
            "square pixels, flat colours and hard edges, with no blur or gradients.",
        ]
        outline = "A dark outline, one pixel thick, around the subject."
    else:
        parts = [
            "Hand-painted 2D game art with soft shading and clear, readable shapes.",
        ]
        outline = "A clean, slightly darker outline around the subject."
    if project.prompts.mood:
        parts.append(f"Mood: {project.prompts.mood}.")
    if project.palette.colours:
        parts.append(f"Use only these colours: {', '.join(project.palette.colours)}.")
    elif project.palette.max_colours:
        parts.append(f"Use no more than {project.palette.max_colours} colours.")
    parts += [
        "Soft light from the top left.",
        outline,
        "Seen straight on, with no perspective.",
    ]
    return " ".join(parts)


def suggest_type_text(project: Project, prompt_type: PromptType) -> str:
    """Suggested composition rules for one kind of asset."""
    text = {
        PromptType.ICON: (
            "A single inventory icon. The whole subject is centred and fully "
            "visible, with an empty margin on every side."
        ),
        PromptType.TILE: (
            "A flat surface texture that fills the whole image from edge to edge. "
            "Lighting and detail are even all over, with no border, no darkened "
            "corners and no single feature that stands out, so it can repeat."
        ),
        PromptType.TERRAIN: (
            "Exactly nine separate pieces of the same platform for a side-view game, "
            "in an even arrangement of 3 columns and 3 rows, with wide empty gaps so "
            "that nothing touches. Every piece is the same size and square. The top "
            "row is the left corner, the middle and the right corner of the walkable "
            "surface. The middle row is the left side, the solid inside and the right "
            "side. The bottom row is the left corner, the middle and the right corner "
            "of the underside. Edges where pieces would meet are cut straight and "
            "filled to the very edge, so that the nine pieces would fit together "
            "like a puzzle. The surface is at the same height in all of the top row. "
            "Lighting is even all over. No other pieces, labels or lines."
        ),
        PromptType.FRAME: (
            "An empty rectangular frame for a game menu, perfectly straight and "
            "symmetrical, with its sides parallel to the image edges. All four "
            "corners match, and the sides between them are plain, even and equally "
            "thick. The middle is empty and shows only the background, and "
            "there is a margin around the outside."
        ),
        PromptType.BUTTON: (
            "One blank game button, a wide rectangle about three times as wide as it "
            "is tall, perfectly straight, with its sides parallel to the image "
            "edges. All four corners match. The face is plain and even, with nothing "
            "on it, because text is added later. There is an empty margin on every "
            "side."
        ),
        PromptType.BAR: (
            "The empty frame of a game status bar, long and narrow, about six times "
            "as wide as it is tall, perfectly straight and level. Both ends match. "
            "Its long opening is a plain rectangle, completely empty, and shows only "
            "the background. There is an empty margin on every side."
        ),
        PromptType.BAR_FILL: (
            "Only the coloured filling of a game status bar: one long, narrow, plain "
            "rectangular strip, about eight times as wide as it is tall, perfectly "
            "straight and level, the same from one end to the other. No frame, "
            "border or end caps. There is an empty margin on every side."
        ),
        PromptType.SPRITE: (
            "A single character or object, upright and centred. All of it is "
            "visible from top to bottom, with an empty margin on every side."
        ),
        PromptType.SHEET: (
            "A sheet of 16 separate icons in a perfectly even grid of 4 columns and "
            "4 rows. Each icon is centred in its own cell, fully visible and about "
            "the same size, with wide empty gaps so that nothing touches. No grid "
            "lines, boxes or labels."
        ),
    }[prompt_type]
    # A sheet is cut into icons, so it is judged at icon size.
    size_key = {PromptType.SHEET: "icon", PromptType.BAR_FILL: "bar"}.get(
        prompt_type, prompt_type.value
    )
    width, height = project.asset_sizes[size_key]
    if min(width, height) <= 64:
        text += (
            f" It will be shown very small, at {width}x{height} pixels, so use bold "
            "shapes, strong contrast and very little fine detail."
        )
    return text


def style_text(project: Project) -> str:
    """The style wording in use: the user's own, or the suggestion."""
    return project.prompts.style.text(suggest_style(project))


def type_text(project: Project, prompt_type: PromptType) -> str:
    """The wording in use for one kind of asset."""
    wording = project.prompts.asset_types[prompt_type.value]
    return wording.text(suggest_type_text(project, prompt_type))


def another_version_text() -> str:
    """What to ask Gemini for with a finished picture of platform pieces attached."""
    return (
        "Make another version of the attached picture, for the same game. Keep the "
        "nine separate pieces in exactly the same places, at exactly the same size and "
        "with the same outlines. Keep the colours, lighting, painting style and plain "
        "background the same too. Only change the small details inside the pieces: "
        "move them, reshape them, or swap them for others that suit the same "
        "material. Add nothing that would look out of place next to the original. The "
        "walkable surface stays at the same height, and the edges where pieces would "
        "meet stay cut straight. Add no other pieces, labels or lines."
    )


def build_prompt(project: Project, prompt_type: PromptType, subject: str) -> str:
    """Assemble the full prompt to paste into Gemini."""
    subject = subject.strip().rstrip(".") or SUBJECT_PLACEHOLDER
    parts = [
        f"Create a 2D game asset: {subject}.",
        type_text(project, prompt_type).strip(),
        style_text(project).strip(),
    ]
    if prompt_type is not PromptType.TILE:  # a tile has no background
        name = project.prompts.background
        if name == TRANSPARENT:
            parts.append(
                "The background is fully transparent: a PNG with a real alpha "
                "channel. Do not draw a checkerboard or any other backdrop."
            )
        else:
            parts.append(
                f"The background is one flat, solid {name} "
                f"({BACKGROUND_COLOURS[name]}), with no gradient, texture or "
                f"pattern. No {name} appears anywhere in the subject."
            )
    parts.append(
        "No cast shadow, text, watermark or signature. Square image, 1024x1024."
    )
    return "\n\n".join(part for part in parts if part)
