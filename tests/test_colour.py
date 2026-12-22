"""Tests for adjusting and matching colours."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from core.colour import ColourSettings, Look, adjust_colours, measure_look
from core.project import PRESETS, ProjectError, create_project
from core.resize import OutputSpec
from core.steps import (
    STEPS_FILE,
    ImageRecord,
    Steps,
    Work,
    apply_set,
    apply_steps,
    load_work,
    save_work,
    steps_for_another,
    usual_from,
    with_shared,
)

WOOD, OAK, IRON = (150, 95, 50), (120, 85, 60), (90, 90, 90)


def picture(colour: tuple[int, int, int], shade: int = 25) -> np.ndarray:
    """A shaded block with a black outline and a white glint, on nothing."""
    rgba = np.zeros((60, 60, 4), np.uint8)
    rgba[5:55, 5:55] = (0, 0, 0, 255)
    shading = np.linspace(-shade, shade, 46)[:, None, None]
    rgba[7:53, 7:53, :3] = np.clip(np.array(colour) + shading, 0, 255)
    rgba[10:12, 10:12, :3] = 255
    rgba[5:55, 5, 3] = 90  # a soft edge
    return rgba


@pytest.mark.parametrize(
    "settings",
    [
        ColourSettings(),
        ColourSettings(match=Look(50, 0, 0), amount=0),
    ],
)
def test_no_change_gives_the_same_pixels(settings: ColourSettings) -> None:
    rgba = picture(WOOD)
    assert adjust_colours(rgba, settings) is rgba


@pytest.mark.parametrize("key", ["brightness", "contrast", "warmth", "strength"])
@pytest.mark.parametrize("value", [-100, 100])
def test_sliders_keep_outlines_glints_and_transparency(key: str, value: int) -> None:
    rgba = picture(WOOD)
    before = rgba.copy()
    changed = adjust_colours(rgba, ColourSettings(**{key: value}))
    assert np.array_equal(rgba, before)
    assert np.array_equal(changed[..., 3], rgba[..., 3])
    assert not changed[rgba[..., 3] == 0].any()
    assert changed[6, 30, :3].max() <= 1
    if key in ("brightness", "contrast"):
        assert changed[10, 10, :3].min() >= 254
    assert not np.array_equal(changed, rgba)


def test_sliders_go_the_right_way() -> None:
    rgba = picture(WOOD)

    def look(**values: int) -> Look:
        return measure_look(adjust_colours(rgba, ColourSettings(**values)))

    usual = measure_look(rgba)
    assert look(brightness=-40).light < usual.light < look(brightness=40).light
    assert look(warmth=-40).b < usual.b < look(warmth=40).b
    assert look(strength=-40).b < usual.b < look(strength=40).b
    grey = adjust_colours(rgba, ColourSettings(strength=-100))[30, 30, :3]
    assert grey.max() - grey.min() <= 1

    def spread(contrast: int) -> int:
        made = adjust_colours(rgba, ColourSettings(contrast=contrast))
        return int(made[50, 30, 0]) - int(made[14, 30, 0])

    assert spread(-60) < spread(0) < spread(60)


def test_matching_gives_the_other_pictures_colours() -> None:
    target = measure_look(picture(OAK))
    full = measure_look(adjust_colours(picture(WOOD), ColourSettings(match=target)))
    for key in ("light", "a", "b"):
        assert getattr(full, key) == pytest.approx(getattr(target, key), abs=1.5)
    half = measure_look(
        adjust_colours(picture(WOOD), ColourSettings(match=target, amount=50))
    )
    start = measure_look(picture(WOOD))
    assert target.light < half.light < start.light
    assert target.b < half.b < start.b


def test_matching_its_own_look_changes_nothing_visible() -> None:
    rgba = picture(WOOD)
    same = adjust_colours(rgba, ColourSettings(match=measure_look(rgba)))
    assert np.abs(same.astype(int) - rgba).max() <= 1


def test_grey_parts_stay_grey_when_matching() -> None:
    rgba = picture(WOOD)
    rgba[7:15, 40:53, :3] = IRON
    target = measure_look(picture((165, 90, 30)))
    iron = adjust_colours(rgba, ColourSettings(match=target))[11, 46, :3].astype(int)
    assert iron.max() - iron.min() <= 3


def test_opposite_colours_are_tinted_and_nothing_breaks() -> None:
    target = measure_look(picture((40, 80, 190)))
    made = adjust_colours(picture(WOOD), ColourSettings(match=target))
    assert measure_look(made).b < 0
    empty = np.zeros((20, 20, 4), np.uint8)
    assert measure_look(empty) is None
    assert adjust_colours(empty, ColourSettings(match=target)) is empty


def test_outlines_hardly_count_when_measuring() -> None:
    thick = picture(WOOD)
    thick[5:30, 5:55, :3] = 0
    thin = picture(WOOD, shade=0)
    thick[30:53, 7:53, :3] = WOOD
    assert measure_look(thick).light == pytest.approx(measure_look(thin).light, abs=1)


def test_a_button_still_lights_up_after_matching() -> None:
    spec = OutputSpec((60, 60), is_frame=True, layout="button")
    target = measure_look(picture(OAK))
    steps = Steps(colour=ColourSettings(match=target))
    images = [(picture(WOOD), steps), (picture((185, 125, 75)), steps)]
    (normal,), (hover,) = apply_set(images, spec)
    lights = [measure_look(piece.pixels).light for piece in (normal, hover)]
    assert lights[0] == pytest.approx(target.light, abs=2)
    assert lights[1] > lights[0] + 8


def test_colours_are_changed_before_everything_else() -> None:
    settings = ColourSettings(warmth=30)
    rgba = picture(WOOD)
    (piece,) = apply_steps(rgba, Steps(colour=settings), OutputSpec((60, 60)))
    assert np.array_equal(piece.pixels, adjust_colours(rgba, settings))


def test_colours_are_saved_and_passed_on_only_when_asked(tmp_path: Path) -> None:
    project = create_project(tmp_path, "Game", PRESETS[0])
    colour = ColourSettings(10, -20, 30, -40, measure_look(picture(OAK)), "oak.png", 70)
    steps = Steps(colour=colour)
    save_work(project, Work({"wood.png": ImageRecord(steps)}))
    assert load_work(project).images["wood.png"].steps == steps
    assert usual_from(steps).colour == ColourSettings()
    assert steps_for_another(steps, ()).colour == colour
    assert with_shared(Steps(), steps).colour == colour
    path = project.folder / STEPS_FILE
    broken = replace(colour, warmth=500)
    save_work(project, Work({"wood.png": ImageRecord(Steps(colour=broken))}))
    with pytest.raises(ProjectError):
        load_work(project)
    assert path.exists()
