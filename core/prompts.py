"""Building the prompts that the user pastes into Gemini."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

from core.actions import ACTIONS, Action, describe_action
from core.creatures import CREATURES, describe_one_sheet, describe_sheets

if TYPE_CHECKING:
    from core.project import Project

SUBJECT_PLACEHOLDER = "[type a subject]"
SAME_STYLE = (
    "Copy the drawing style of that picture exactly: the same colours, the same eyes, "
    "the same shading and highlights, and an outline of the same colour and thickness. "
    "Add nothing that it doesn't have, and leave nothing out."
)
SHEET_LAYOUT = (
    "a landscape image, 4:3, at the highest resolution you can, with poses in even "
    "columns and rows, played from left to right and then the next row. Every pose is "
    "in the middle of its own cell, with wide empty gaps, so that no pose touches "
    "another. No numbers, grid lines or boxes."
)
ASK_FOR_NEXT = "Are you ready for the next?"
LIGHT = "Soft light from the top left."
VIEW = "Seen straight on, with no perspective."
# The game mirrors a character to face left, which would mirror its light too.
CHARACTER_LIGHT = "Soft light from straight above."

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
    CHARACTER = "character"
    ANIMATION = "animation"
    # Creatures, one for each entry of CREATURES.
    BOUNCER = "bouncer"
    TWO_LEGGED = "two_legged_walker"
    FOUR_LEGGED = "four_legged_walker"
    FLYER = "flyer"


CHARACTERS = (PromptType.CHARACTER, PromptType.ANIMATION)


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
        LIGHT,
        outline,
        VIEW,
    ]
    return " ".join(parts)


def suggest_type_text(project: Project, prompt_type: PromptType) -> str:
    """Suggested composition rules for one kind of asset."""
    if prompt_type.value in CREATURES:
        return _creature_rules(project, prompt_type)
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
        PromptType.CHARACTER: (
            "One character for a side-view game, standing relaxed and facing right. "
            "Seen from the side at eye level, turned just enough towards the viewer to "
            "read the face. The whole body is visible, with an empty margin on every "
            "side. Both feet are flat on the ground, slightly apart, and the arms are "
            "a little away from the body, so that every limb can be told apart. The arm "
            "and the leg on the far side of the body (on the right in the picture) are "
            "clearly darker than the near ones: their sleeve, skin and boot are all "
            "painted as if in deep shade. Hair and clothes stay close to the body, and a robe, "
            "skirt or coat ends above the knees, so that both legs are visible."
        ),
        PromptType.ANIMATION: (
            "It is exactly the same character in every pose, and the same as in the "
            "attached picture: face, hair, clothes, colours, proportions and level of "
            "detail. It is seen from the side and faces right, also in the last pose. "
            "It is drawn at the same size everywhere, never enlarged to fill the space, "
            "and moves on the spot in the middle of its own cell. Whenever it stands, "
            "its feet are at the same height as in the rest of the row. Anything it "
            "holds stays in the same hand, at the same length. The arm and the leg on the "
            "far side of the body are clearly darker than the near ones, in every pose. "
            "There are wide empty gaps, so that no pose "
            "touches another. No motion lines, trails, glow, dust or other effects, "
            "and no numbers, grid lines or boxes."
        ),
    }[prompt_type]
    height = project.asset_sizes["character"][1]
    if prompt_type is PromptType.CHARACTER:
        return f"{text} {_simple_enough(height)}"
    if prompt_type is PromptType.ANIMATION:
        return (
            f"{text} In the game the character is only {height} pixels tall, so add no "
            "detail that the attached picture doesn't have."
        )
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


def _creature_rules(project: Project, prompt_type: PromptType) -> str:
    """How a creature is built, and what must stay the same in all of its pictures."""
    creature = CREATURES[prompt_type.value]
    height = project.asset_sizes["character"][1]
    if height <= 80:
        look = "a few big shapes in at most 8 flat colours, with a thick outline"
    elif height <= 160:
        look = "big, plain shapes in about 12 colours, with a bold outline"
    else:
        look = "clear, plain shapes in a limited set of colours, with a bold outline"
    return (
        "The creature: a side-view game creature that faces right in every picture. "
        f"{creature.body} In the game it is at most {height} pixels tall, so it is made "
        f"of {look}, without details that would be too small to see.\n\n"
        "In every picture it is exactly the same creature as in picture 1. "
        f"{SAME_STYLE} {_steady(prompt_type)}"
    )


def _steady(prompt_type: PromptType) -> str:
    """What must not change from pose to pose."""
    ground = (
        "Whenever it touches the ground, that is at the same height as in the other "
        "poses of its row. "
        if CREATURES[prompt_type.value].on_ground
        else ""
    )
    return (
        "It is drawn at the same size in every pose, never enlarged to fill the space. "
        f"{ground}No motion lines, trails, glow, dust or other effects."
    )


def _simple_enough(height: int) -> str:
    """Ask for a character with no more detail than its size in the game can show."""
    text = f"In the game the character is only {height} pixels tall, so draw it simply: "
    if height <= 80:
        text += (
            "about three heads tall, with a large head, large hands and dots for eyes, "
            "made of a few big shapes in at most 8 flat colours with a thick outline."
        )
    elif height <= 160:
        text += (
            "about four heads tall, with a slightly large head and hands and a simple "
            "face, made of big, plain shapes in about 12 colours with a bold outline."
        )
    else:
        text += "clear, plain shapes in a limited set of colours, with a bold outline."
    return (
        f"{text} Leave out everything that would be too small to see, such as rivets, "
        "stitches, scratches, thin straps, chain mail and patterns on the clothes."
    )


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


def _background(project: Project) -> str:
    name = project.prompts.background
    if name == TRANSPARENT:
        return (
            "The background is fully transparent: a PNG with a real alpha channel. Do "
            "not draw a checkerboard or any other backdrop."
        )
    return (
        f"The background is one flat, solid {name} ({BACKGROUND_COLOURS[name]}), with "
        f"no gradient, texture or pattern. No {name} appears anywhere in the subject."
    )


def build_sheet_prompt(
    project: Project, prompt_type: PromptType, action: str, subject: str = ""
) -> str:
    """The prompt for one sheet of a creature, to go with the picture of its design.

    The project's style is left out. The picture shows it already, and words for it
    could pull Gemini away from the picture.
    """
    subject = subject.strip().rstrip(".")
    wording = project.prompts.asset_types[prompt_type.value]
    parts = [
        "Create an animation sheet for a 2D game with exactly the creature in the "
        f"attached picture{f' ({subject})' if subject else ''}. {SAME_STYLE} It faces "
        "right in every pose.",
        wording.custom.strip() if wording.is_edited else _steady(prompt_type),
        describe_one_sheet(
            CREATURES[prompt_type.value], action, project.prompts.creature_poses
        ),
        f"The sheet is {SHEET_LAYOUT}",
        _background(project),
        "No cast shadow, text, watermark or signature.",
    ]
    return "\n\n".join(part for part in parts if part)


def build_prompt(
    project: Project,
    prompt_type: PromptType,
    subject: str,
    action: Action = ACTIONS[0],
) -> str:
    """Assemble the full prompt to paste into Gemini.

    ``action`` is what the character does, for an animation. That prompt goes with a
    picture of the character, so its ``subject`` may be left empty.
    """
    subject = subject.strip().rstrip(".")
    style = style_text(project).strip()
    creature = CREATURES.get(prompt_type.value)
    if prompt_type in CHARACTERS or creature:
        style = style.replace(LIGHT, CHARACTER_LIGHT).replace(VIEW, "").strip()
    if prompt_type is PromptType.ANIMATION:
        who = f" ({subject})" if subject else ""
        opening = (
            "Create an animation sheet for a 2D game, with the character in the "
            f"attached picture{who}."
        )
    elif creature:
        opening = (
            f"We will make {len(creature.sheets) + 1} pictures of one creature for a 2D "
            f"game, one at a time: {subject or SUBJECT_PLACEHOLDER}.\n\n"
            f"Make only ONE picture per reply. After each picture, stop and write "
            f"“{ASK_FOR_NEXT}” in the chat, never inside the picture. Then wait for my "
            "answer."
        )
    else:
        opening = f"Create a 2D game asset: {subject or SUBJECT_PLACEHOLDER}."
    parts = [opening]
    if prompt_type is PromptType.ANIMATION:
        parts.append(describe_action(action))
    parts += [type_text(project, prompt_type).strip(), style]
    if creature:
        parts += [
            "PICTURE 1, the design: the creature alone, in the pose described above, "
            "with an empty margin on every side. Square image.",
            f"PICTURES 2 to 5 are animation sheets. Each is {SHEET_LAYOUT}",
            describe_sheets(creature, project.prompts.creature_poses),
        ]
    if prompt_type is not PromptType.TILE:  # a tile has no background
        parts.append(_background(project))
    if creature:
        parts.append(
            "No picture has a cast shadow, text, a watermark or a signature.\n\n"
            f"Now make picture 1 only, then stop and ask “{ASK_FOR_NEXT}”"
        )
        return "\n\n".join(part for part in parts if part)
    # Poses in rows need more width than a square gives them.
    shape = "Square image, 1024x1024."
    if prompt_type is PromptType.ANIMATION:
        shape = "Landscape image, 4:3."
    parts.append(f"No cast shadow, text, watermark or signature. {shape}")
    return "\n\n".join(part for part in parts if part)
