"""Tests for keeping a whole project in one file."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from core.character import AnimationSettings
from core.export import export_asset, load_manifest
from core.project import (
    PRESETS,
    Project,
    ProjectError,
    create_project,
    list_projects,
    load_project,
    save_project,
)
from core.project_file import (
    open_project_file,
    publish_with_project,
    save_project_file,
)
from core.steps import ImageRecord, Steps, Work, load_work, save_work

NUDGED = AnimationSettings(order=(1, 3, 2), nudges=((3, 0.1, -0.05),))


@pytest.fixture
def project(tmp_path: Path) -> Project:
    made = create_project(tmp_path / "mine", "Föx & Co", PRESETS[-1])
    made.godot_folder = "C:/Users/somebody/games/fox"
    save_project(made)
    Image.fromarray(np.full((9, 8, 3), 70, np.uint8)).save(made.input_folder / "A b.png")
    (made.input_folder / "notes.txt").write_text("private")
    export_asset(made, "icon", "icon_a", np.full((5, 5, 4), 200, np.uint8))
    record = ImageRecord(Steps(animation=NUDGED), exported_ids=("icon_a",))
    save_work(made, Work(images={"A b.png": record}))
    return made


def test_a_project_comes_back_as_it_was(project: Project, tmp_path: Path) -> None:
    file = tmp_path / "fox.artsuite"
    save_project_file(project, file)
    folder = open_project_file(file, tmp_path / "theirs")
    again = load_project(folder)
    assert (again.name, again.art_style) == (project.name, project.art_style)
    there, here = again.input_folder / "A b.png", project.input_folder / "A b.png"
    assert there.read_bytes() == here.read_bytes()  # the untouched original
    assert load_work(again).images == load_work(project).images
    assert load_work(again).images["A b.png"].steps.animation == NUDGED
    assert load_manifest(again) == load_manifest(project)
    assert (again.output_folder / "assets/icons/icon_a.png").is_file()
    assert not list((tmp_path / "theirs").glob(".opening*"))


def test_nothing_private_is_in_the_file(project: Project, tmp_path: Path) -> None:
    file = tmp_path / "fox.artsuite"
    save_project_file(project, file)
    with zipfile.ZipFile(file) as archive:
        assert "input/notes.txt" not in archive.namelist()
        for name in archive.namelist():
            assert b"somebody" not in archive.read(name)
    assert load_project(open_project_file(file, tmp_path / "x")).godot_folder is None
    assert project.godot_folder  # it is still known here


def test_opening_never_replaces_a_project(project: Project, tmp_path: Path) -> None:
    file, root = tmp_path / "fox.artsuite", project.folder.parent
    save_project_file(project, file)
    before = (project.folder / "steps.json").read_bytes()
    second, third = open_project_file(file, root), open_project_file(file, root)
    assert load_project(second).name == "Föx & Co 2"
    assert load_project(third).name == "Föx & Co 3"
    assert len(list_projects(root)) == 3
    assert (project.folder / "steps.json").read_bytes() == before


def test_a_published_zip_opens_too(project: Project, tmp_path: Path) -> None:
    published = tmp_path / "art.zip"
    assert publish_with_project(project, published) == 1
    with zipfile.ZipFile(published) as archive:
        assert "artsuite/assets/icons/icon_a.png" in archive.namelist()
        assert "F_x_Co.artsuite" in archive.namelist()  # beside what the game needs
    folder = open_project_file(published, tmp_path / "theirs")
    assert (folder / "input/A b.png").is_file()


def changed(source: Path, target: Path, **files: bytes) -> Path:
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(target, "w") as new:
        for name in old.namelist():
            if name not in files:
                new.writestr(name, old.read(name))
        for name, data in files.items():
            new.writestr(name, data)
    return target


def test_files_stay_inside_the_project(project: Project, tmp_path: Path) -> None:
    good, root = tmp_path / "fox.artsuite", tmp_path / "theirs"
    save_project_file(project, good)
    bad = {
        "../outside.png": b"x",
        "input/../../outside.png": b"x",
        "input/C:evil.png": b"x",
        "input/con.png": b"x",
        "input/run.exe": b"x",
        "/outside.png": b"x",
        "output/assets/../../../outside.png": b"x",
        "output/assets/icons/a.gd": b"x",
        "anything.txt": b"x",
    }
    folder = open_project_file(changed(good, tmp_path / "bad.artsuite", **bad), root)
    assert [p.name for p in (folder / "input").iterdir()] == ["A b.png"]
    assert not list(tmp_path.rglob("outside.png")) and not list(root.rglob("*.exe"))
    assert not list(root.rglob("*.gd")) and not (folder / "anything.txt").exists()


def test_damaged_files_leave_nothing_behind(project: Project, tmp_path: Path) -> None:
    good, root = tmp_path / "fox.artsuite", tmp_path / "theirs"
    save_project_file(project, good)
    text = json.dumps({"manifest_version": 1, "assets": {"../../x": {"type": "icon"}}})
    cases = [
        changed(good, tmp_path / "1.artsuite", **{"project.json": b"{"}),
        changed(good, tmp_path / "2.artsuite", **{"steps.json": b"[]"}),
        changed(good, tmp_path / "3.artsuite", **{"output/ui_manifest.json": text.encode()}),
        tmp_path / "4.artsuite",
        tmp_path / "5.zip",
        tmp_path / "missing.artsuite",
    ]
    cases[3].write_bytes(good.read_bytes()[:300])
    empty = io.BytesIO()
    with zipfile.ZipFile(empty, "w") as archive:
        archive.writestr("artsuite/ASSETS.md", "old")
    cases[4].write_bytes(empty.getvalue())
    for case in cases:
        with pytest.raises(ProjectError):
            open_project_file(case, root)
    assert not root.exists() or not list(root.iterdir())
