"""Tests for saved steps and undo."""

from dataclasses import replace
from pathlib import Path

import pytest

from core.background import BackgroundSettings
from core.frame import FrameSettings
from core.outline import OutlineSettings
from core.project import PRESETS, Project, ProjectError, create_project
from core.resize import OutputSpec, ResizeSettings
from core.sheet import SheetSettings
from core.steps import (
    History,
    ImageRecord,
    Steps,
    Work,
    load_work,
    output_spec,
    save_work,
    start_from,
    usual_from,
)


def steps(tolerance: int) -> Steps:
    return Steps(BackgroundSettings(tolerance=tolerance))


@pytest.fixture
def project(tmp_path: Path) -> Project:
    return create_project(tmp_path, "Test", PRESETS[0])


def test_steps_survive_save_and_load(project: Project) -> None:
    assert load_work(project) == Work()
    images = {
        "ring.png": ImageRecord(
            Steps(
                BackgroundSettings(("#FF00FF", "#CCCCCC"), 20, 0, 80, False, ((3, 4),)),
                resize=ResizeSettings(
                    True, (48, 96), False, 2, "bottom", 7.5, 10, 20, 35, 8
                ),
                outline=OutlineSettings(3, "#112233"),
                sheet=SheetSettings(True, 2, 8, -5, 9, 3),
                frame=FrameSettings(
                    False, -1.5, (0.1, 0.2, 0.3, 0.4), "tile", "tile_fit", False, "plain",
                    "#102030",
                ),
            ),
            "sprite",
            "Gold ring",
            ("sprite_gold_ring_01", "sprite_gold_ring_02"),
            touched=True,
            saved_steps=Steps(resize=ResizeSettings(True, sharpen=5)),
        ),
        "hover.png": ImageRecord(
            Steps(frame=FrameSettings(fill_inset=(0.1, 0.25), stretches="wide")),
            "button",
            "play",
            part="hover",
            chosen=True,
        ),
        "plain é.jpg": ImageRecord(),
    }
    work = Work(images, {"frame": Steps(outline=OutlineSettings(1))}, "frame")
    save_work(project, work)
    assert load_work(project) == work


@pytest.mark.parametrize(
    "content",
    [
        "{",
        "[]",
        '{"version": 1, "images": {"a": {"background": {"tolerance": 900}}}}',
        '{"version": 1, "images": {"a": {"background": {"colours": ["red"]}}}}',
        '{"version": 1, "images": {"a": {"resize": {"size": [0, 5]}}}}',
        '{"version": 1, "images": {"a": {"resize": {"align": "left"}}}}',
        '{"version": 1, "images": {"a": {"sheet": {"rows": 0}}}}',
        '{"version": 1, "images": {"a": {"outline": {"colour": ""}}}}',
    ],
)
def test_damaged_file_is_reported_and_kept(project: Project, content: str) -> None:
    path = project.folder / "steps.json"
    path.write_text(content)
    with pytest.raises(ProjectError, match="damaged"):
        load_work(project)
    assert path.read_text() == content


def test_images_saved_before_resizing_existed_stay_full_size(
    project: Project,
) -> None:
    (project.folder / "steps.json").write_text(
        '{"version": 1, "images": {"a.png": {"background": {}, '
        '"asset": {"type": "icon", "name": "a", "exported_id": "icon_a"}}}}'
    )
    record = load_work(project).images["a.png"]
    assert not record.steps.resize.enabled and not record.steps.sheet.enabled
    assert record.exported_ids == ("icon_a",)
    assert not record.changed_since_saving()  # nobody knows, so assume not


def test_spec_follows_the_project(project: Project) -> None:
    project.palette.max_colours = 12
    assert output_spec(project, "sprite") == OutputSpec((32, 32), True, (), 12)


def test_undo_and_redo() -> None:
    history = History(steps(1))
    history.push(steps(2))
    history.push(steps(3))
    history.undo()
    assert history.current == steps(2)
    history.redo()
    assert history.current == steps(3)
    history.undo()
    history.push(steps(9))
    assert not history.can_redo
    history.undo()
    history.undo()
    history.undo()
    assert history.current == steps(1) and not history.can_undo


def test_one_slider_drag_is_one_undo() -> None:
    history = History(steps(1))
    for value in (2, 3, 4):
        history.push(steps(value), "tolerance")
    history.end_merge()
    history.push(steps(5), "tolerance")
    history.undo()
    assert history.current == steps(4)
    history.undo()
    assert history.current == steps(1)


def test_usual_settings_carry_over_without_image_specific_parts() -> None:
    steps = Steps(
        BackgroundSettings(("#FF00FF",), tolerance=30, holes=((1, 2),)),
        SheetSettings(True, 4, 4, 7, 8, inset=16),
        ResizeSettings(True, trim=False, sharpen=50, block=9.0, shift_x=5),
        OutlineSettings(1),
    )
    usual = usual_from(steps)
    sheet = start_from(usual, ("#FA00FA",), (8, 6))
    assert sheet.background == BackgroundSettings(("#FA00FA",), tolerance=30)
    assert sheet.sheet == SheetSettings(True, 8, 6, 0, 0, 16)
    assert sheet.resize == ResizeSettings(True, trim=False, sharpen=50)
    assert sheet.outline == OutlineSettings(1)
    single = start_from(usual, (), None)
    assert not single.sheet.enabled and single.sheet.inset == 16
    assert single.background.colours == ()


def test_usual_settings_are_learned_from_older_projects(project: Project) -> None:
    (project.folder / "steps.json").write_text(
        '{"version": 1, "images": {'
        '"a.png": {"resize": {"enabled": true, "sharpen": 50}, '
        '"asset": {"type": "icon", "exported_ids": ["icon_a"]}}, '
        '"b.png": {"resize": {"enabled": true, "sharpen": 9}, '
        '"asset": {"type": "tile"}}}}'
    )
    work = load_work(project)
    assert list(work.usual) == ["icon"] and work.usual["icon"].resize.sharpen == 50
    assert work.images["a.png"].touched


def test_changes_after_saving_are_noticed(project: Project) -> None:
    steps = Steps(resize=ResizeSettings(True))
    saved = ImageRecord(
        steps,
        "button",
        "Play",
        ("ui_button_play_hover",),
        touched=True,
        part="hover",
        saved_steps=steps,
    )
    sharper = replace(steps, resize=ResizeSettings(True, sharpen=90))
    assert not saved.changed_since_saving()
    assert not replace(saved, asset_name="play").changed_since_saving()
    assert not replace(saved, exported_ids=()).changed_since_saving()
    changed = replace(saved, steps=sharper)
    assert changed.changed_since_saving()
    assert replace(saved, asset_name="Quit").changed_since_saving()
    assert replace(saved, asset_name="").changed_since_saving()
    assert replace(saved, part="normal").changed_since_saving()
    save_work(project, Work({"a.png": saved, "b.png": changed}))
    assert load_work(project).images == {"a.png": saved, "b.png": changed}


def test_a_sheet_is_unchanged_whatever_its_cells_are_numbered() -> None:
    cells = ("icon_ore_01", "icon_ore_16")
    record = ImageRecord(Steps(), "icon", "ore", cells, saved_steps=Steps())
    assert not record.changed_since_saving()
    assert replace(record, asset_name="gem").changed_since_saving()
