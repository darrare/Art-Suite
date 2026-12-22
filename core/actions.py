"""What a character can do, and the poses that show it."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Action:
    """One movement, as the poses to draw in the order they are played.

    Every action that isn't a loop begins with the character standing. That gives all
    of a character's sheets a pose in common, so their sizes can be compared.
    """

    key: str
    label: str
    title: str  # as used in "the character ..."
    columns: int
    rows: int
    loops: bool
    poses: tuple[str, ...]
    note: str = ""


ACTIONS: tuple[Action, ...] = (
    Action(
        "idle",
        "Stand still (breathing)",
        "stands still and breathes calmly",
        2,
        2,
        True,
        (
            "Stands relaxed, breathed out.",
            "Breathing in: the chest and shoulders rise a little.",
            "Breathed in: the chest and shoulders are at their highest.",
            "Breathing out: the chest and shoulders sink again.",
        ),
        "The differences are small, and the feet don't move at all.",
    ),
    Action(
        "walk",
        "Walk",
        "walks at a steady pace",
        4,
        2,
        True,
        (
            "The NEAR leg reaches forward and its heel touches the ground. The far leg "
            "is stretched out behind.",
            "The near foot is flat and carries the weight, with the knee bent. The body "
            "is at its lowest.",
            "The near leg is straight under the body. The far leg swings past it, with "
            "the knee bent.",
            "The body is at its highest, on the toes of the near foot. The far knee is "
            "lifted in front.",
            "The FAR leg reaches forward and its heel touches the ground. The near leg "
            "is stretched out behind.",
            "The far foot is flat and carries the weight, with the knee bent. The body "
            "is at its lowest.",
            "The far leg is straight under the body. The near leg swings past it, with "
            "the knee bent.",
            "The body is at its highest, on the toes of the far foot. The near knee is "
            "lifted in front.",
        ),
        "The near leg is the one closest to the viewer. Poses 5 to 8 are not copies of "
        "poses 1 to 4, because the other leg is in front. An empty hand swings against "
        "the legs.",
    ),
    Action(
        "run",
        "Run",
        "runs fast, leaning forward",
        3,
        2,
        True,
        (
            "The NEAR foot lands under the body, with the knee bent. The far leg is "
            "folded up behind.",
            "The near leg pushes off, stretched out behind. The far knee is high in "
            "front.",
            "Both feet are off the ground, with the far leg reaching forward.",
            "The FAR foot lands under the body, with the knee bent. The near leg is "
            "folded up behind.",
            "The far leg pushes off, stretched out behind. The near knee is high in "
            "front.",
            "Both feet are off the ground, with the near leg reaching forward.",
        ),
        "The near leg is the one closest to the viewer. Poses 4 to 6 are not copies of "
        "poses 1 to 3, because the legs have changed places.",
    ),
    Action(
        "jump",
        "Jump",
        "jumps straight up and lands",
        3,
        2,
        False,
        (
            "Stands ready.",
            "Crouches low to jump, with the arms back.",
            "Rises: the body is stretched and the feet have just left the ground.",
            "The highest point: the knees are pulled up a little.",
            "Falls: the legs reach down and the arms are up.",
            "Lands: the knees are deeply bent.",
        ),
        "The game itself moves the character up, so draw every pose in the middle of "
        "its cell and not higher up.",
    ),
    Action(
        "attack",
        "Attack",
        "attacks once, with the weapon it holds or else with a fist",
        3,
        2,
        False,
        (
            "Stands ready.",
            "Draws the weapon back over the shoulder, with the weight on the back foot.",
            "The weapon is as far back as it goes, and the body is twisted to strike.",
            "Strikes: steps forward, with the weapon stretched out in front at chest "
            "height.",
            "Follows through: the weapon is low in front, and the body leans forward.",
            "Straightens up again, almost standing ready.",
        ),
        "The weapon keeps the same length and shape, and stays inside its own cell.",
    ),
    Action(
        "hurt",
        "Get hurt",
        "is hit from the front and recovers",
        2,
        2,
        False,
        (
            "Stands ready.",
            "Is hit: the head and shoulders jerk back.",
            "Leans back as far as it goes, with the eyes shut.",
            "Finds its balance again.",
        ),
    ),
    Action(
        "die",
        "Die",
        "is defeated and falls down",
        3,
        2,
        False,
        (
            "Stands, but staggers.",
            "The knees give way.",
            "Kneels, with the head down.",
            "Falls forward onto the hands.",
            "The body reaches the ground.",
            "Lies still on the ground.",
        ),
        "It lies at the same height as its feet stood. No blood.",
    ),
)

def own_action(text: str) -> Action:
    """An action in the user's own words, such as "drinks a potion"."""
    return Action("own", "Something else", text.strip().rstrip("."), 3, 2, False, ())


def describe_action(action: Action) -> str:
    """The part of a prompt that says which poses to draw, and where."""
    count = action.columns * action.rows
    parts = [
        f"The action: the character {action.title}. Exactly {count} poses, in an even "
        f"arrangement of {action.columns} columns and {action.rows} rows, played from "
        "left to right and then the next row."
    ]
    if action.poses:
        parts.append(
            "\n".join(f"{i}. {pose}" for i, pose in enumerate(action.poses, start=1))
        )
    else:
        parts.append(
            "The first pose stands ready. The others are spread evenly over the "
            "movement, and each is clearly different from the one before."
        )
    ending = [action.note] if action.note else []
    if action.loops:
        ending.append("It repeats, so the last pose leads back into the first.")
    if ending:
        parts.append(" ".join(ending))
    return "\n\n".join(parts)
