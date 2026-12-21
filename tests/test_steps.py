"""Tests for saved steps and undo."""

from pathlib import Path

import pytest

from core.background import BackgroundSettings
from core.outline import OutlineSettings
from core.project import PRESETS, Project, ProjectError, create_project
from core.resize import OutputSpec, ResizeSettings
from core.sheet import SheetSettings
from core.steps import History, ImageRecord, Steps, load_records, output_spec, save_records


def steps(tolerance: int) -> Steps:
    return Steps(BackgroundSettings(tolerance=tolerance))


@pytest.fixture
def project(tmp_path: Path) -> Project:
    return create_project(tmp_path, "Test", PRESETS[0])


def test_steps_survive_save_and_load(project: Project) -> None:
    assert load_records(project) == {}
    images = {
        "ring.png": ImageRecord(
            Steps(
                BackgroundSettings(("#FF00FF", "#CCCCCC"), 20, 0, 80, False, ((3, 4),)),
                resize=ResizeSettings(
                    True, (48, 96), False, 2, "bottom", 7.5, 10, 20, 35, 8
                ),
                outline=OutlineSettings(3, "#112233"),
                sheet=SheetSettings(True, 2, 8, -5, 9, 3),
            ),
            "sprite",
            "Gold ring",
            ("sprite_gold_ring_01", "sprite_gold_ring_02"),
        ),
        "plain é.jpg": ImageRecord(),
    }
    save_records(project, images)
    assert load_records(project) == images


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
        load_records(project)
    assert path.read_text() == content


def test_images_saved_before_resizing_existed_stay_full_size(
    project: Project,
) -> None:
    (project.folder / "steps.json").write_text(
        '{"version": 1, "images": {"a.png": {"background": {}, '
        '"asset": {"type": "icon", "name": "a", "exported_id": "icon_a"}}}}'
    )
    record = load_records(project)["a.png"]
    assert not record.steps.resize.enabled and not record.steps.sheet.enabled
    assert record.exported_ids == ("icon_a",)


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
