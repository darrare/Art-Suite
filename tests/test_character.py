"""Tests for turning sheets of poses into a character."""

from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
import pytest

from core.character import (
    ActionSheet,
    AnimationSettings,
    Character,
    compare_sizes,
    film_strip,
    pose_pictures,
    usual_playing,
    find_pose_grid,
    find_poses,
    make_character,
)
from core.export import make_asset_id
from core.outline import OutlineSettings
from core.project import (
    PRESETS,
    Project,
    ProjectError,
    create_project,
    load_project,
    save_project,
)
from core.resize import OutputSpec, ResizeSettings
from core.steps import (
    animation_details,
    ImageRecord,
    Steps,
    Work,
    apply_steps,
    load_work,
    output_spec,
    save_work,
    steps_for_another,
    usual_from,
)
from core.ui_kit import Identity, guess_identity, in_order, is_part

CELL = 200
TALL = 100  # the made-up character, drawn at this height
SKIN, HAIR, COAT = (230, 180, 150, 255), (90, 50, 20, 255), (30, 80, 200, 255)
STEEL = (200, 200, 210, 255)


def figure(height: int = TALL) -> np.ndarray:
    """A character with a head, a body and two legs, 40 wide."""
    art = np.zeros((height, 40, 4), np.uint8)
    art[:12, 6:34] = HAIR
    art[12:30, 10:32] = SKIN
    art[18:22, 24:27] = HAIR  # an eye, so it looks to the right
    art[30:-20] = COAT
    art[-20:, 6:16] = HAIR
    art[-20:, 24:34] = HAIR
    return art


def sheet(
    places: list[tuple[int, int]], columns: int = 2, art: np.ndarray | None = None
) -> np.ndarray:
    """Figures on a clear sheet. A place is the middle and the feet, in their cell."""
    rows = -(-len(places) // columns)
    result = np.zeros((rows * CELL, columns * CELL, 4), np.uint8)
    for index, (middle, feet) in enumerate(places):
        put(result, index, columns, middle, feet, figure() if art is None else art)
    return result


def put(
    result: np.ndarray, index: int, columns: int, middle: int, feet: int, art: np.ndarray
) -> None:
    top = index // columns * CELL + feet - art.shape[0]
    left = index % columns * CELL + middle - art.shape[1] // 2
    part = result[top : top + art.shape[0], left : left + art.shape[1]]
    part[art[..., 3] > 0] = art[art[..., 3] > 0]


def action(
    picture: np.ndarray,
    name: str = "idle",
    settings: AnimationSettings = AnimationSettings(),
    columns: int = 2,
) -> ActionSheet:
    rows = picture.shape[0] // CELL
    return ActionSheet(name, find_poses(picture, rows, columns), settings)


def made(*sheets: ActionSheet, height: int = 50, **options: object) -> Character:
    spec = options.pop("spec", OutputSpec((height, height), action="idle"))
    settings = ResizeSettings(True, **options)
    character = make_character(sheets, settings, spec)
    assert character is not None
    return character


def rows_used(frame: np.ndarray) -> tuple[int, int]:
    used = np.flatnonzero((frame[..., 3] >= 128).any(axis=1))
    return int(used[0]), int(used[-1]) + 1


def middle(frame: np.ndarray) -> float:
    weight = frame[..., 3].sum(axis=0, dtype=np.float64)
    return float((weight * np.arange(len(weight))).sum() / weight.sum())


def test_uneven_feet_line_up_exactly() -> None:
    character = made(action(sheet([(100, 160), (100, 163), (100, 158), (100, 161)])))
    frames = list(character.animations[0].frames.values())
    assert rows_used(frames[0]) == (character.feet[1] - 50, character.feet[1])
    for frame in frames[1:]:
        np.testing.assert_array_equal(frame, frames[0])
    loose = AnimationSettings(grounded=False)
    drawn = made(action(sheet([(100, 160), (100, 164)]), settings=loose))
    first, second = drawn.animations[0].frames.values()
    assert rows_used(second)[1] - rows_used(first)[1] == 2  # 4 pixels at half size


def test_two_actions_stand_in_the_same_place() -> None:
    # The second sheet was drawn off to one side, and lower.
    idle = action(sheet([(100, 160), (100, 160)]))
    attack = action(sheet([(117, 171), (140, 171)]), "attack")
    character = made(idle, attack)
    stands, strikes = character.animations
    np.testing.assert_array_equal(stands.frames[1], strikes.frames[1])
    # Within a sheet the step forward stays: 23 pixels, at half size.
    moved = middle(strikes.frames[2]) - middle(strikes.frames[1])
    assert abs(moved - 11.5) <= 0.05


def test_crouching_does_not_enlarge_and_a_raised_sword_does_not_shrink() -> None:
    picture = sheet([(100, 160), (100, 160)])
    crouched, sword = figure(70), figure()
    picture[:, CELL:] = 0
    put(picture, 1, 2, 100, 160, crouched)
    lifted = np.zeros((150, 40, 4), np.uint8)
    lifted[50:] = sword
    lifted[:60, 18:22] = STEEL
    attack = sheet([(100, 170), (100, 170)])
    attack[:, CELL:] = 0
    put(attack, 1, 2, 100, 170, lifted)
    character = made(action(picture), action(attack, "attack"))
    idle, strike = character.animations
    feet = character.feet[1]
    assert rows_used(idle.frames[2]) == (feet - 35, feet)
    assert rows_used(strike.frames[1]) == (feet - 50, feet)
    assert rows_used(strike.frames[2]) == (feet - 75, feet)
    assert strike.size == 100 and strike.compared


def test_poses_in_between_fill_the_same_time() -> None:
    picture = sheet([(100, 160), (100, 160), (120, 160), (100, 160)])
    walks = action(picture, "walk", AnimationSettings(order=(1, 1, 3), between=3))
    strikes = action(picture, "attack", AnimationSettings(order=(1, 3), between=1))
    walk, attack = made(walks, strikes).animations
    assert walk.order == (1, 1, 3) and walk.frame_rate == 4 * walk.speed
    rest, there = (1, 1, 1, 1), ((1, 3, 1), (1, 3, 2), (1, 3, 3))
    assert walk.played == (*rest, 1, *there, 3, (3, 1, 1), (3, 1, 2), (3, 1, 3))
    assert attack.played == (1, (1, 3, 1), 3, 3)  # it doesn't go back to the start
    assert set(walk.frames) == set(walk.played)
    places = [middle(walk.frames[frame]) for frame in (1, *there, 3)]
    assert places == sorted(places)
    assert middle(walk.frames[1, 3, 2]) == pytest.approx((places[0] + places[-1]) / 2, abs=1)
    assert film_strip(attack).shape[1] == 3 * attack.frames[1].shape[1]


def test_pictures_for_the_list_share_a_size_and_the_ground() -> None:
    squashed = figure(60)
    picture = sheet([(100, 160), (100, 160), (100, 120), (100, 160)])
    picture[:CELL, CELL:] = 0
    put(picture, 1, 2, 100, 160, squashed)
    chosen = AnimationSettings(order=(1, 2, 3))
    (walk,) = made(action(picture, "walk", chosen)).animations
    pictures = pose_pictures(walk)
    assert set(pictures) == {1, 2, 3, 4} and len({p.shape for p in pictures.values()}) == 1
    lowest = {number: rows_used(p)[1] for number, p in pictures.items()}
    assert lowest[1] == lowest[2] and lowest[3] < lowest[1] - 15
    assert abs(lowest[4] - lowest[1]) <= 1  # left out, but shown in the same way


def test_ground_is_found_when_most_poses_are_in_the_air() -> None:
    feet = [160, 160, 130, 110, 108, 108, 110, 160]
    (hop,) = made(action(sheet([(100, f) for f in feet]), "walk")).animations
    ground = [rows_used(hop.frames[n])[1] for n in hop.order]
    assert ground[0] == ground[1] == ground[7]
    assert [ground[0] - g for g in ground[2:7]] == [15, 25, 26, 26, 25]


def test_details_for_the_game() -> None:
    chosen = AnimationSettings(order=(1, 2, 1, 3), speed=9, loops=False, between=1)
    character = made(
        action(sheet([(100, 160)] * 4)),
        action(sheet([(100, 160), (120, 130), (100, 160)]), "attack", chosen),
    )
    moves = animation_details(character, "attack")["animation"]
    animation = character.animation("attack")
    strip = film_strip(animation)
    wide, tall = moves["frame_width"], moves["frame_height"]
    assert (wide, tall) == character.size and moves["speed"] == 18
    assert moves["loops"] is False and len(moves["frames"]) == 8
    assert moves["pictures"] == len(set(animation.played)) < 8
    for index, frame in zip(moves["frames"], animation.played, strict=True):
        row, column = divmod(index, moves["columns"])
        there = strip[row * tall : (row + 1) * tall, column * wide : (column + 1) * wide]
        assert np.array_equal(there, animation.frames[frame])
    assert moves["feet"] == {"x": character.feet[0], "y": character.feet[1]}
    first = character.animations[0]
    top, bottom = rows_used(first.frames[1])
    assert moves["body"]["height"] == bottom - top
    with pytest.raises(ProjectError):
        animation_details(character, "run")


def test_more_poses_play_faster_and_take_as_long() -> None:
    usual, own = AnimationSettings(), AnimationSettings(speed=5)
    assert usual_playing("walk", usual, 6) == usual_playing("walk", usual, 4) == (8, True)
    assert usual_playing("walk", usual, 16) == (21, True)
    assert usual_playing("walk", own, 16) == (5, True)


def test_pixel_art_has_no_poses_in_between() -> None:
    picture = sheet([(100, 160), (120, 160)])
    spec = OutputSpec((50, 50), pixel_art=True, action="idle")
    smooth = action(picture, settings=AnimationSettings(between=3))
    (idle,) = made(smooth, spec=spec).animations
    assert idle.between == 0 and idle.played == idle.order == (1, 2)


def test_a_squashing_creature_keeps_its_size() -> None:
    """A slime is all head, and its flat poses look like a larger one."""

    def slimes(*shapes: tuple[int, int, int]) -> np.ndarray:
        picture = np.zeros((2 * CELL, 2 * CELL, 4), np.uint8)
        for index, (wide, tall, up) in enumerate(shapes):
            left, bottom = index % 2 * CELL + CELL // 2, index // 2 * CELL + 180 - up
            y, x = np.mgrid[: 2 * CELL, : 2 * CELL] + 0.5
            inside = ((x - left) / wide * 2) ** 2 + (
                (y - bottom + tall / 2) / tall * 2
            ) ** 2 <= 1
            picture[inside] = COAT
        return picture

    idle = action(slimes((104, 80, 0), (110, 75, 0), (104, 80, 0), (99, 85, 0)))
    hop = action(slimes((128, 60, 0), (80, 104, 5), (96, 88, 44), (108, 76, 0)), "walk")
    character = made(idle, hop)
    assert [a.size for a in character.animations] == pytest.approx([100, 100], abs=2)
    # Its underside gets wider and narrower, which isn't sliding.
    for frame in character.animations[0].frames.values():
        assert abs(middle(frame) - character.feet[0] + 0.5) < 0.1
    smaller = action(slimes((102, 48, 0), (64, 83, 5), (77, 70, 44), (86, 61, 0)), "walk")
    assert made(idle, smaller).animations[1].size == pytest.approx(125, abs=3)
    ground = character.feet[1]
    lowest = [rows_used(f)[1] for f in character.animations[1].frames.values()]
    assert lowest[0] == lowest[3] == ground and lowest[2] < ground - 20


def test_planted_feet_do_not_slide_but_steps_stay() -> None:
    leaning = figure()
    leaning[:60] = np.roll(leaning[:60], 4, axis=1)  # the body moves, the feet don't
    picture = sheet([(100, 160), (100, 160), (103, 162), (120, 160)])
    picture[:CELL, CELL:] = 0
    put(picture, 1, 2, 96, 160, leaning)
    for name in ("idle", "attack", "walk"):  # also when it plays over and over
        frames = made(action(picture, name)).animations[0].frames
        feet = [middle(frame[-12:]) for frame in frames.values()]
        assert abs(feet[1] - feet[0]) < 0.05 and abs(feet[2] - feet[0]) < 0.05
        assert abs(feet[3] - feet[0] - 10) < 0.05
        leant = (middle(leaning) - middle(figure())) / 2  # at half size
        assert abs(middle(frames[2]) - middle(frames[1]) - leant) < 0.05
    loose = AnimationSettings(grounded=False)
    frames = made(action(picture, settings=loose)).animations[0].frames
    assert abs(middle(frames[2][-12:]) - middle(frames[1][-12:]) + 2) < 0.05


def test_a_pose_in_the_air_stays_there() -> None:
    character = made(action(sheet([(100, 160), (100, 130)]), "jump"))
    stands, flies = character.animations[0].frames.values()
    assert rows_used(stands)[1] - rows_used(flies)[1] == 15


def test_loose_and_crossing_pieces_stay_whole() -> None:
    picture = sheet([(100, 160), (100, 160)])
    picture[150:154, 170:195] = STEEL  # dropped, near the next cell
    picture[80:84, CELL + 120 : CELL + 130] = STEEL
    picture[60:64, 100:215] = STEEL  # held by the first, into the second cell
    found = find_poses(picture, 1, 2)
    first, second = found.poses
    assert first.pixels[..., 3].any(axis=0).sum() == 215 - 80
    assert not first.is_cut and not second.is_cut
    assert not (second.pixels[:, :5] == STEEL).all(axis=2).any()
    assert (first.pixels == STEEL).all(axis=2).sum() == 4 * 25 + 4 * 115


def test_touching_poses_are_cut_and_reported() -> None:
    picture = sheet([(100, 160), (100, 160)])
    picture[60:64, 100:300] = STEEL
    found = find_poses(picture, 1, 2)
    assert [pose.is_cut for pose in found.poses] == [True, True]
    assert all(pose.pixels.shape[1] == 120 for pose in found.poses)


def test_specks_and_empty_cells_are_ignored() -> None:
    picture = sheet([(100, 160), (100, 160), (100, 160)])
    picture[10, 10] = STEEL
    picture[390, 390] = STEEL
    found = find_poses(picture, 2, 2)
    assert [pose.number for pose in found.poses] == [1, 2, 3]
    assert found.poses[0].pixels.shape[:2] == (TALL, 40)


@pytest.mark.parametrize("rows, columns", [(1, 1), (1, 4), (2, 2), (2, 3), (2, 4)])
def test_the_arrangement_is_found(rows: int, columns: int) -> None:
    places = [(100, 160)] * (rows * columns)
    assert find_pose_grid(sheet(places, columns)) == (rows, columns)


def test_the_arrangement_is_found_without_the_last_pose() -> None:
    picture = sheet([(100, 160)] * 5, 3)
    picture[150:154, 185:215] = STEEL  # a dropped sword on the line isn't a pose
    assert find_pose_grid(picture) == (2, 3)
    assert find_pose_grid(np.zeros((100, 100, 4), np.uint8)) is None


def test_a_sheet_drawn_larger_is_brought_back() -> None:
    idle = action(sheet([(100, 160), (100, 160)]))
    art = cv2.resize(figure(), None, fx=1.25, fy=1.25, interpolation=cv2.INTER_AREA)
    larger = action(sheet([(100, 160), (100, 160)], art=art), "attack")
    assert abs(compare_sizes(idle.sheet, larger.sheet) - 1.25) < 0.03
    attack = made(idle, larger).animation("attack")
    top, bottom = rows_used(attack.frames[1])
    assert attack.compared and abs(bottom - top - 50) <= 1
    # The user's own size wins.
    own = replace(larger, settings=AnimationSettings(size=100))
    top, bottom = rows_used(made(idle, own).animation("attack").frames[1])
    assert abs(bottom - top - 62.5) <= 1


def test_another_character_is_not_compared() -> None:
    idle = action(sheet([(100, 160), (100, 160)]))
    block = np.zeros((TALL, 40, 4), np.uint8)
    block[:] = (240, 240, 40, 255)
    other = action(sheet([(100, 160), (100, 160)], art=block), "walk")
    assert compare_sizes(idle.sheet, other.sheet) is None
    walk = made(idle, other).animation("walk")
    assert walk.size == 100 and not walk.compared


def test_poses_can_be_left_out_repeated_and_moved() -> None:
    far = sheet([(100, 160), (100, 160), (100, 160), (100, 160)])
    far[250:254, 210:390] = STEEL  # a very wide fourth pose
    full = made(action(far))
    settings = AnimationSettings(order=(3, 1, 1, 9), nudges=((1, 0.1, 0.2),), speed=7)
    character = made(action(far, settings=settings))
    walk = character.animations[0]
    assert walk.order == (3, 1, 1) and set(walk.frames) == {1, 3} and walk.speed == 7
    assert character.size[0] < full.size[0]  # no room for what isn't used
    assert rows_used(walk.frames[3])[1] - rows_used(walk.frames[1])[1] == 10
    lefts = [np.flatnonzero(walk.frames[n][..., 3].any(axis=0))[0] for n in (3, 1)]
    assert lefts[1] - lefts[0] == 5
    strip = film_strip(walk)
    assert strip.shape[:2] == (character.size[1], character.size[0] * 2)
    np.testing.assert_array_equal(strip[:, : character.size[0]], walk.frames[3])
    # Leaving out everything would leave nothing to play.
    everything = AnimationSettings(order=(9,))
    assert made(action(far, settings=everything)).animations[0].order == (1, 2, 3, 4)


def test_mirroring_keeps_the_character_in_place() -> None:
    picture = sheet([(100, 160), (100, 160)])
    picture[60:64, 300:380] = STEEL
    character = made(action(picture))
    assert character.size[0] == 2 * character.feet[0]
    for frame in character.animations[0].frames.values():
        assert frame.shape == (character.size[1], character.size[0], 4)
        assert not frame[:, [0, -1], 3].any() and not frame[[0, -1], :, 3].any()


def test_a_border_is_part_of_the_height() -> None:
    idle = action(sheet([(100, 160), (100, 160)]))
    spec = OutputSpec((50, 50), action="idle")
    character = make_character(
        [idle], ResizeSettings(True), spec, OutlineSettings(2, "#FF0000")
    )
    frame = character.animations[0].frames[1]
    assert rows_used(frame) == (character.feet[1] - 50, character.feet[1])
    lowest = frame[character.feet[1] - 1, character.feet[0] + 4]
    assert tuple(lowest[:3]) == (255, 0, 0) and lowest[3] > 200


@pytest.mark.parametrize("pixel_project", [True, False])
def test_pixel_art_is_hard_and_shares_one_palette(pixel_project: bool) -> None:
    rng = np.random.default_rng(1)
    pictures = [sheet([(100, 160), (100, 160)]) for _ in range(2)]
    for picture in pictures:
        seen = picture[..., 3] > 0
        noise = rng.integers(-20, 20, (int(seen.sum()), 3))
        picture[seen, :3] = np.clip(picture[seen, :3] + noise, 0, 255)
    spec = OutputSpec((50, 50), pixel_project, action="idle")
    character = made(
        action(pictures[0]),
        action(pictures[1], "attack"),
        spec=spec,
        pixels=not pixel_project,
        colour_limit=6,
    )
    frames = [f for a in character.animations for f in a.frames.values()]
    assert {int(v) for f in frames for v in np.unique(f[..., 3])} == {0, 255}
    colours = np.concatenate([f[f[..., 3] > 0] for f in frames])
    assert len(np.unique(colours, axis=0)) <= 6
    for frame in frames:
        assert rows_used(frame) == (character.feet[1] - 50, character.feet[1])


# --- Saved settings and names ---


@pytest.fixture
def project(tmp_path: Path) -> Project:
    return create_project(tmp_path, "Test", PRESETS[-1])


def test_apply_steps_gives_one_strip(project: Project) -> None:
    spec = output_spec(project, "character", "walk")
    assert spec.is_character and not output_spec(project, "icon").is_character
    picture = sheet([(100, 160)] * 4)
    steps = replace(Steps(), resize=ResizeSettings(True))
    steps = replace(steps, sheet=replace(steps.sheet, rows=2, columns=2))
    (piece,) = apply_steps(picture, steps, spec)
    width, height = piece.character.size
    assert piece.pixels.shape == (height, 4 * width, 4)
    (nothing,) = apply_steps(np.zeros_like(picture), steps, spec)
    assert nothing.character is None


def test_animation_settings_survive_save_and_load(project: Project) -> None:
    animation = AnimationSettings(
        90, False, (2, 1, 1), ((1, 0.05, -0.1), (2, 0.0, 0.02)), 14, True
    )
    record = ImageRecord(
        replace(Steps(), animation=animation), "character", "mage", part="drinks_potion"
    )
    save_work(project, Work({"a.png": record}))
    assert load_work(project).images["a.png"] == record
    assert record.asset_id() == "character_mage_drinks_potion"
    # They belong to one sheet only.
    for other in (usual_from(record.steps), steps_for_another(record.steps, ())):
        assert other.animation == AnimationSettings()


def test_moving_a_pose_back_forgets_it() -> None:
    settings = AnimationSettings(nudges=((1, 0.1, 0.0),))
    assert settings.nudged(2, 0.0, 0.3) == ((1, 0.1, 0.0), (2, 0.0, 0.3))
    assert settings.nudged(1, 0.0, 0.0) == ()
    assert settings.nudge(1) == (0.1, 0.0) and settings.nudge(2) == (0.0, 0.0)


@pytest.mark.parametrize(
    "file_name, expected",
    [
        ("MageIdle.png", Identity("character", "mage", "idle")),
        ("MageRun.png", Identity("character", "mage", "run")),
        ("warrior_swing.png", Identity("character", "warrior", "attack")),
        ("SlimeWalk16.png", Identity("character", "slime", "walk")),
        ("WizardCast.png", Identity("character", "wizard", "cast")),
        ("character_red_knight_walk.png", Identity("character", "red_knight", "walk")),
        ("Mage.png", Identity("icon", "mage")),
        ("run.png", Identity("icon", "run")),
        ("icon_sword_attack.png", Identity("icon", "icon_sword_attack")),
        ("btn_attack.png", Identity("button", "attack", "normal")),
    ],
)
def test_file_names_of_actions(file_name: str, expected: Identity) -> None:
    assert guess_identity(file_name, "icon") == expected


def test_own_actions_are_parts() -> None:
    assert is_part("character", "walk") and is_part("character", "drinks_potion")
    assert not is_part("character", "") and not is_part("character", "Drinks potion")
    assert not is_part("button", "walk") and is_part("icon", "")
    assert in_order("character", ["casts", "run", "idle"]) == ["idle", "run", "casts"]
    assert make_asset_id("character", "Red Knight") == "character_red_knight"


def test_older_projects_get_the_sprite_height(project: Project) -> None:
    project.asset_sizes["sprite"] = (40, 72)
    save_project(project)
    path = project.folder / "project.json"
    text = path.read_text(encoding="utf-8").replace('"character": [', '"former": [', 1)
    path.write_text(text, encoding="utf-8")
    assert load_project(project.folder).asset_sizes["character"] == (72, 72)
