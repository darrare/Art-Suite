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
    speed: int = 10  # poses per second, to begin with
    strides: bool = False  # the second row is the first with the other leg


# Both legs look the same, so without this Gemini draws one step twice.
STRIDES = (
    "NEAR is the leg closer to the viewer: it is drawn in front of the other one, in its "
    "normal colours. FAR is the leg behind it: it is partly hidden, and clearly darker. "
    "The top row is a step with one leg, and the bottom row is the same step with the "
    "other leg. So the body in each pose of the bottom row is the same as in the pose "
    "above it, but the darker leg now does what the normal leg did, and the other way "
    "round. No two poses are the same."
)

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
        speed=3,
    ),
    Action(
        "walk",
        "Walk",
        "walks at a steady pace",
        3,
        2,
        True,
        (
            "A long step: the NEAR leg reaches forward to the right, with its heel on "
            "the ground. The FAR leg slants back to the left, on its toes.",
            "The NEAR leg stands straight under the body, with its foot flat. The FAR "
            "leg passes behind it, with the knee bent and the foot lifted.",
            "The NEAR leg slants back to the left, and its heel comes off the ground. "
            "The FAR leg swings forward to the right, with its foot just above the "
            "ground.",
            "A long step: the FAR leg reaches forward to the right, with its heel on "
            "the ground. The NEAR leg slants back to the left, on its toes.",
            "The FAR leg stands straight under the body, with its foot flat. The NEAR "
            "leg passes in front of it, with the knee bent and the foot lifted.",
            "The FAR leg slants back to the left, and its heel comes off the ground. "
            "The NEAR leg swings forward to the right, with its foot just above the "
            "ground.",
        ),
        "An empty hand swings against the legs. A hand that holds something stays "
        "almost still.",
        speed=8,
        strides=True,
    ),
    Action(
        "run",
        "Run",
        "runs fast, leaning forward",
        3,
        2,
        True,
        (
            "Lands on the NEAR foot, right under the body, with that knee bent. The FAR "
            "leg is folded up behind, to the left.",
            "Pushes off: the NEAR leg is stretched out behind to the left, with only its "
            "toes on the ground. The FAR knee is high in front, to the right.",
            "Flies: both feet are clearly off the ground. The FAR leg reaches forward to "
            "the right, and the NEAR leg trails behind to the left.",
            "Lands on the FAR foot, right under the body, with that knee bent. The NEAR "
            "leg is folded up behind, to the left.",
            "Pushes off: the FAR leg is stretched out behind to the left, with only its "
            "toes on the ground. The NEAR knee is high in front, to the right.",
            "Flies: both feet are clearly off the ground. The NEAR leg reaches forward "
            "to the right, and the FAR leg trails behind to the left.",
        ),
        "In the two flying poses the feet are higher than in the rest of the row, and "
        "the head is not lower.",
        speed=12,
        strides=True,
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
        speed=8,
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
        "cast",
        "Cast a spell (quick)",
        "casts a quick spell, with the staff it holds or else with an open hand",
        3,
        2,
        False,
        (
            "Stands ready.",
            "Starts leaning the staff forward. The hand moves forward slightly and tilts "
            "just a bit.",
            "The staff and hand go forward just a little more.",
            "The staff and hand reach the farthest they will.",
            "The staff and hand start moving back to the original position.",
            "Straightens up again, almost standing ready.",
        ),
        "The feet stay where they are. The staff keeps the same length and shape, and "
        "stays inside its own cell.",
        speed=12,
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
        speed=8,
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
        speed=7,
    ),
)


def find_action(key: str) -> Action | None:
    """One of ``ACTIONS``, or None for an action in the user's own words."""
    return next((action for action in ACTIONS if action.key == key), None)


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
    if action.strides:
        parts.append(STRIDES)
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
        ending.append(
            "It repeats, so the last pose leads back into the first without being a copy "
            "of it."
        )
    if ending:
        parts.append(" ".join(ending))
    return "\n\n".join(parts)
