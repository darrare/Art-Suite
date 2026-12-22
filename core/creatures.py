"""Simple creatures, by the way they move, and the poses that show it."""

from __future__ import annotations

from dataclasses import dataclass

from core.actions import Action


# Columns and rows of a sheet, by how many poses it has.
POSE_GRIDS: dict[int, tuple[int, int]] = {4: (2, 2), 8: (4, 2), 16: (4, 4)}


# What happens in turn, and in how many of 16 poses. Slow parts get more of them, as
# every pose is shown for as long. Always even, so that 8 poses can be made of it too.
Timing = tuple[tuple[int, str], ...]


@dataclass(frozen=True)
class Creature:
    """One way of moving, with everything Gemini is asked to draw for it.

    Every kind has the same actions, under the names that ``core.actions`` uses, so a
    game can treat all of its creatures alike. The movements are chosen to be easy to
    draw, with no legs that have to take turns.
    """

    body: str  # how it is built and stands in the first picture
    sheets: tuple[Action, ...]
    timing: dict[str, Timing]  # for sheets with more poses, by action
    on_ground: bool = True


def _sheet(
    key: str, title: str, loops: bool, poses: tuple[str, ...], note: str = ""
) -> Action:
    label = {"idle": "Idle", "walk": "Walk", "attack": "Attack", "die": "Die"}[key]
    return Action(key, label, title, 2, 2, loops, poses, note)


CREATURES: dict[str, Creature] = {
    "bouncer": Creature(
        "It is one soft, round body without arms or legs. It rests on the ground on its "
        "flat underside, a little wider than it is tall. When it squashes or stretches "
        "it keeps the same amount of body: lower means wider, and taller means "
        "narrower.",
        (
            _sheet(
                "idle",
                "rests on the spot and wobbles gently",
                True,
                (
                    "At rest, in the same shape as in picture 1.",
                    "Sinks a little: slightly lower and wider.",
                    "At rest again, with the top leaning slightly to the right.",
                    "Rises a little: slightly taller and narrower.",
                ),
                "The differences are small, and the underside stays on the ground.",
            ),
            _sheet(
                "walk",
                "makes one hop",
                True,
                (
                    "Squashed flat on the ground, ready to jump: much lower and wider.",
                    "Leaps: stretched tall and narrow, with its underside just off the "
                    "ground.",
                    "The highest point: a round shape, clearly above the ground.",
                    "Lands: its underside touches the ground and starts to spread.",
                ),
            ),
            _sheet(
                "attack",
                "throws itself forward to hit",
                False,
                (
                    "At rest, in the same shape as in picture 1.",
                    "Pulls back quickly: leans to the left and squashes a little.",
                    "Hits: stretched far to the right, with an open mouth if it has one.",
                    "Springs back, almost in its resting shape.",
                ),
            ),
            _sheet(
                "die",
                "is defeated and melts away",
                False,
                (
                    "At rest, but the face shows pain.",
                    "Sags: the top sinks in and the sides spread.",
                    "Half melted: a low mound with closed eyes.",
                    "A flat puddle on the ground.",
                ),
            ),
        ),
        {
            "walk": (
                (2, "Squashes down fast, much lower and wider. The last one is flattest."),
                (2, "Shoots up, stretched tall and narrow, and leaves the ground."),
                (2, "Still rises, but slows down, and gets round again."),
                (
                    2,
                    "Floats at the top of the hop, with about half of its own height of "
                    "empty space below it. It hardly moves up or down.",
                ),
                (2, "Falls faster and faster, stretched a little. Still in the air."),
                (2, "Hits the ground and splats at once, as flat as at the start."),
                (4, "Springs back, a little too tall at first, and comes to rest."),
            ),
            "attack": (
                (4, "Pulls back slowly to the left and squashes. Its face turns angry."),
                (2, "Shoots far forward to the right, and its mouth opens wide."),
                (2, "Stretched as far as it goes, with the mouth wide open."),
                (4, "Springs back, and its mouth closes."),
                (4, "Wobbles a little, less and less, and rests."),
            ),
            "die": (
                (2, "Is hit: it flinches, and its face shows pain."),
                (4, "Sags slowly: the top sinks in and the sides spread."),
                (4, "Melts faster into a low mound. Its eyes close."),
                (4, "Flows out into a flat puddle, slower and slower."),
                (2, "Lies still as a flat puddle."),
            ),
        },
    ),
    "two_legged_walker": Creature(
        "It stands on two legs, a little hunched, with both feet flat on the ground and "
        "slightly apart. Its arms hang a little away from the body, so that every limb "
        "can be told apart. Its hands are empty. Clothes end above the knees.",
        (
            _sheet(
                "idle",
                "stands and sways slowly",
                True,
                (
                    "Stands as in picture 1.",
                    "The chest and shoulders rise a little.",
                    "The upper body leans slightly forward, and the arms follow.",
                    "The chest and shoulders sink, and the head hangs a little lower.",
                ),
                "The differences are small, and the feet don't move at all.",
            ),
            _sheet(
                "walk",
                "shambles forward, dragging one leg behind it",
                True,
                (
                    "The leg nearest to the viewer reaches forward, to the right. The "
                    "other leg is stretched out behind, to the left.",
                    "The weight is on the front leg, with its knee bent. The body sways "
                    "forward.",
                    "The body is upright over the front leg. The back leg is dragged "
                    "closer, with its foot on the ground.",
                    "The feet are close together, and the front foot lifts slightly for "
                    "the next step.",
                ),
                "The same leg is in front in every pose, and the other one always drags "
                "behind. They never change places.",
            ),
            _sheet(
                "attack",
                "swipes once with both arms",
                False,
                (
                    "Stands as in picture 1.",
                    "Raises both arms a little, with the weight on the back foot.",
                    "Swipes: both arms are stretched out in front, to the right, and the "
                    "body leans forward.",
                    "Pulls the arms back, almost standing as before.",
                ),
                "The feet stay where they are.",
            ),
            _sheet(
                "die",
                "is defeated and falls down",
                False,
                (
                    "Stands, but staggers.",
                    "On its knees, with hanging arms.",
                    "Falls forward onto its hands.",
                    "Lies still on the ground, with its head to the right.",
                ),
                "It lies at the same height as its feet stood. No blood.",
            ),
        ),
        {
            "walk": (
                (4, "The leg nearest to the viewer swings slowly forward, to the right."),
                (2, "That foot drops onto the ground, and the body lurches forward."),
                (6, "The other leg is dragged up from behind, with its foot on the ground."),
                (4, "The body sways upright again, and the front foot starts to lift."),
            ),
            "attack": (
                (4, "Raises both arms slowly and leans back."),
                (2, "Swipes fast: both arms swing far forward, to the right."),
                (4, "Hangs forward with stretched arms."),
                (6, "Pulls the arms back slowly and stands as before."),
            ),
            "die": (
                (2, "Is hit and staggers."),
                (4, "Sinks slowly to its knees, with hanging arms."),
                (4, "Tips forward, faster and faster, and hits the ground."),
                (6, "Settles and lies still on the ground."),
            ),
        },
    ),
    "four_legged_walker": Creature(
        "It stands on four legs, seen exactly from the side, with all four feet flat on "
        "the ground. The legs are clearly apart, so that each can be seen. The tail is "
        "held away from the body.",
        (
            _sheet(
                "idle",
                "stands and breathes calmly",
                True,
                (
                    "Stands as in picture 1.",
                    "The chest and back rise a little.",
                    "The head is slightly raised, and the tail has moved a little.",
                    "The chest and back sink again.",
                ),
                "The differences are small, and the feet don't move at all.",
            ),
            _sheet(
                "walk",
                "runs in long bounds",
                True,
                (
                    "Gathered: the back is arched, and all four feet are close together "
                    "under the body, just off the ground.",
                    "Pushes off: both back legs are stretched out behind on the ground, "
                    "and both front legs lift forward.",
                    "Stretched: all four feet are clearly off the ground, with the front "
                    "legs reaching to the right and the back legs to the left.",
                    "Lands on both front legs, while both back legs swing forward under "
                    "the body.",
                ),
                "The two front legs move together as a pair, and so do the two back "
                "legs.",
            ),
            _sheet(
                "attack",
                "lunges forward and bites once",
                False,
                (
                    "Stands as in picture 1.",
                    "Crouches a little, with the head low and the weight at the back.",
                    "Bites: the front of the body lunges to the right, with the jaws "
                    "wide open.",
                    "The jaws are shut, and it is almost standing as before.",
                ),
                "The back feet stay where they are.",
            ),
            _sheet(
                "die",
                "is defeated and collapses",
                False,
                (
                    "Stands, but its head hangs low.",
                    "The front legs give way, and the chest reaches the ground.",
                    "The back legs give way too, and it lies on its belly.",
                    "Lies still on its side, with its legs to the right.",
                ),
                "It lies at the same height as its feet stood. No blood.",
            ),
        ),
        {
            "walk": (
                (2, "Gathered: the back is arched, and all four feet are under the body."),
                (2, "Pushes off fast with both back legs."),
                (
                    6,
                    "Flies, stretched out: all four feet are clearly off the ground. It "
                    "hardly moves up or down.",
                ),
                (2, "Lands on both front legs."),
                (4, "Both back legs swing forward under the body, and the back arches."),
            ),
            "attack": (
                (4, "Crouches slowly, with the head low and the weight at the back."),
                (2, "Lunges fast to the right, with the jaws wide open."),
                (2, "The jaws snap shut at the farthest point."),
                (8, "Pulls back slowly and stands as before."),
            ),
            "die": (
                (2, "Is hit, and its head drops."),
                (4, "The front legs give way, and the chest reaches the ground."),
                (4, "The back legs give way too, and it rolls onto its side."),
                (6, "Settles and lies still on its side."),
            ),
        },
    ),
    "flyer": Creature(
        "It hovers in the air, seen from the side and turned slightly towards the "
        "viewer, so that both wings are visible. Both wings are raised. Its feet, if it "
        "has any, are tucked against the body.",
        (
            _sheet(
                "idle",
                "hovers on the spot, beating its wings",
                True,
                (
                    "Both wings are raised high, as in picture 1.",
                    "Both wings beat down: they are level and spread wide, with the tips "
                    "bent up.",
                    "Both wings are down, below the body.",
                    "Both wings come up again: half folded, with the tips hanging down.",
                ),
                "Both wings always do the same. The body is upright and stays in the "
                "middle of its cell.",
            ),
            _sheet(
                "walk",
                "flies forward, beating its wings",
                True,
                (
                    "Both wings are raised high.",
                    "Both wings beat down: they are level and spread wide, with the tips "
                    "bent up.",
                    "Both wings are down, below the body.",
                    "Both wings come up again: half folded, with the tips hanging down.",
                ),
                "The body leans clearly forward, to the right, in every pose. Both wings "
                "always do the same.",
            ),
            _sheet(
                "attack",
                "darts forward and bites once",
                False,
                (
                    "Hovers with both wings raised, as in picture 1.",
                    "Pulls back a little, with the wings spread wide.",
                    "Bites: the body darts to the right, with the mouth wide open and "
                    "the wings swept back.",
                    "The mouth is shut, and it almost hovers as before.",
                ),
            ),
            _sheet(
                "die",
                "is defeated and drops from the air",
                False,
                (
                    "Hovers, but is hit: the head jerks back.",
                    "The wings crumple, and the body tips over.",
                    "Falls upside down, with limp wings pointing up.",
                    "Lies still on its back, with the wings spread flat.",
                ),
                "The game itself moves it down, so draw every pose in the middle of its "
                "cell. No blood.",
            ),
        ),
        {
            "walk": (
                (4, "Both wings beat down fast, from high above to below the body."),
                (4, "Both wings are low, and their tips follow. The body rises a little."),
                (6, "Both wings come up slowly, half folded, with hanging tips."),
                (2, "Both wings are high again and spread out."),
            ),
            "attack": (
                (4, "Pulls back slowly, with the wings spread wide."),
                (2, "Darts fast to the right, with the wings swept back and the mouth open."),
                (2, "Bites at the farthest point."),
                (8, "Flaps back slowly and hovers as before."),
            ),
            "die": (
                (2, "Is hit: the head jerks back."),
                (4, "The wings crumple, and the body tips over."),
                (4, "Falls upside down, with limp wings pointing up."),
                (2, "Hits the ground."),
                (4, "Settles and lies still on its back, with the wings spread flat."),
            ),
        },
        on_ground=False,
    ),
}


def describe_sheets(creature: Creature, poses: int = 4) -> str:
    """The pictures that follow the design, with their poses spelled out.

    ``poses`` is how many each action gets. Idle always has 4: its movements are so
    small that ArtSuite can calculate the poses in between, and larger drawings are
    sharper.
    """
    return "\n\n".join(
        f"PICTURE {number}, {sheet.label}: {_describe_sheet(creature, sheet, poses)}"
        for number, sheet in enumerate(creature.sheets, start=2)
    )


def describe_one_sheet(creature: Creature, action: str, poses: int = 4) -> str:
    """The poses of one action, for a prompt that goes with a picture of the design."""
    sheet = next(sheet for sheet in creature.sheets if sheet.key == action)
    text = _describe_sheet(creature, sheet, poses).replace("picture 1", "that picture")
    return text[0].upper() + text[1:]


def _describe_sheet(creature: Creature, sheet: Action, poses: int) -> str:
    count = 4 if sheet.key == "idle" else poses
    moments = _describe_poses(sheet, count, creature.timing.get(sheet.key))
    return f"the creature {sheet.title}. {moments}"


def _describe_poses(sheet: Action, count: int, timing: Timing | None) -> str:
    columns, rows = POSE_GRIDS[count]
    lines = [f"Exactly {count} poses in {columns} columns and {rows} rows."]
    ending = []
    if count == len(sheet.poses) or timing is None:
        lines += [f"Pose {i}: {pose}" for i, pose in enumerate(sheet.poses, start=1)]
    else:
        lines[0] += (
            " They are the frames of ONE movement, and each is shown for the same short "
            "time. So the poses set the speed: where it moves fast, each pose is very "
            "different from the one before, and where it moves slowly, only a little."
        )
        first = 1
        for share, text in timing:
            last = first + share * count // 16 - 1
            where = f"Pose {first}" if first == last else f"Poses {first} to {last}"
            lines.append(f"{where}: {text}")
            first = last + 1
    if sheet.loops:
        ending.append(f"It repeats, so pose {count} leads back into pose 1.")
    if sheet.note:
        ending.append(sheet.note)
    return "\n".join([*lines, *([" ".join(ending)] if ending else [])])
