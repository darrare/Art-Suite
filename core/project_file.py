"""A whole project in one file, to keep or to give to somebody.

It holds the untouched input pictures and the settings of every tool, not only the
finished art. So nothing has to be undone when it is opened: every change to a picture,
such as a pose that was moved, is still a setting that can be changed again.

The file is a zip with the project's own folders inside::

    project.json    steps.json    input/...    output/...

It may come from somebody else, so nothing in it is trusted.
"""

from __future__ import annotations

import io
import os
import re
import shutil
import zipfile
from dataclasses import replace
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

from core.export import ASSET_FOLDERS, MANIFEST_FILE, load_manifest
from core.handoff import ASSETS_FILE, PROMPTS_FILE, publish_zip, update_package
from core.image_io import IMAGE_EXTENSIONS, list_images
from core.project import (
    PROJECT_FILE,
    Project,
    ProjectError,
    free_project_name,
    is_safe_file_name,
    load_project,
    project_text,
    save_project,
)
from core.steps import STEPS_FILE, load_work

SUFFIX = ".artsuite"
MOST_BYTES = 4_000_000_000  # once unpacked, so a tiny file can't fill the disk
MOST_FILES = 20_000


def project_file_name(project: Project) -> str:
    """A file name to suggest for the project file."""
    name = re.sub(r"[^A-Za-z0-9]+", "_", project.name).strip("_") or "project"
    return f"{name}{SUFFIX}"


def save_project_file(project: Project, target: Path) -> None:
    """Write the project, as it was last saved, to one file.

    Raises:
        ProjectError: if it can't be read or written.
    """
    part = target.with_name(target.name + ".tmp")
    try:
        part.write_bytes(_packed(project))
        os.replace(part, target)
    except OSError as error:
        part.unlink(missing_ok=True)
        raise ProjectError(
            f"The project file couldn't be saved: {error.strerror}."
        ) from error


def publish_with_project(project: Project, target: Path) -> int:
    """Zip the package for the game together with the project file.

    Returns how many assets it holds.

    Raises:
        ProjectError: if the package isn't complete or the zip can't be written.
    """
    return publish_zip(
        project, target, lambda: {project_file_name(project): _packed(project)}
    )


def _packed(project: Project) -> bytes:
    update_package(project)
    packed = io.BytesIO()
    try:
        with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as archive:
            # Where the game is on this computer is nobody else's business.
            settings = project_text(replace(project, godot_folder=None))
            archive.writestr(PROJECT_FILE, settings)
            steps = project.folder / STEPS_FILE
            if steps.is_file():
                archive.write(steps, STEPS_FILE)
            for path in list_images(project.input_folder):
                archive.write(path, f"input/{path.name}")
            output = project.output_folder
            files = [output / n for n in (MANIFEST_FILE, ASSETS_FILE, PROMPTS_FILE)]
            files += sorted((output / "assets").rglob("*"))
            for path in files:
                name = path.relative_to(project.folder).as_posix()
                if path.is_file() and _belongs(name):
                    archive.write(path, name)
    except OSError as error:
        raise ProjectError(
            f"The project couldn't be read: {error.strerror}."
        ) from error
    return packed.getvalue()


def open_project_file(source: Path, root: Path) -> Path:
    """Unpack a project as a new one under ``root``, and return its folder.

    ``source`` is a project file, or a published zip with one inside. A project that
    is already there is never touched; the new one gets a number after its name.

    Raises:
        ProjectError: if it doesn't hold a project, or a damaged one.
    """
    try:
        with zipfile.ZipFile(source) as outer:
            inner = [n for n in outer.namelist() if re.fullmatch(r"[^/\\]+\.artsuite", n)]
            if PROJECT_FILE in outer.namelist():
                return _unpack(outer, root)
            if not inner:
                raise ProjectError(
                    f"{source.name} doesn't have an ArtSuite project inside. Zips "
                    "published before ArtSuite had project files hold only the "
                    "finished art."
                )
            _check_size(outer)
            with zipfile.ZipFile(io.BytesIO(outer.read(inner[0]))) as archive:
                return _unpack(archive, root)
    except (OSError, ValueError, zipfile.BadZipFile, RuntimeError, KeyError) as error:
        raise ProjectError(
            f"{source.name} couldn't be opened. It may be damaged, or not an ArtSuite "
            "project file."
        ) from error


def _unpack(archive: zipfile.ZipFile, root: Path) -> Path:
    _check_size(archive)
    root.mkdir(parents=True, exist_ok=True)
    # Next to the other projects, so that moving it into place can't fail halfway.
    with TemporaryDirectory(dir=root, prefix=".opening_") as temporary:
        folder = Path(temporary) / "project"
        (folder / "input").mkdir(parents=True)
        for entry in archive.infolist():
            if entry.is_dir() or not _belongs(entry.filename):
                continue
            target = folder.joinpath(*PurePosixPath(entry.filename).parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as packed, target.open("wb") as unpacked:
                shutil.copyfileobj(packed, unpacked)
        project = load_project(folder)  # complains if anything is damaged
        load_work(project)
        load_manifest(project)
        project.godot_folder = None
        project.name, name = free_project_name(root, project.name)
        save_project(project)
        final = root / name
        os.rename(folder, final)
    return final


def _check_size(archive: zipfile.ZipFile) -> None:
    entries = archive.infolist()
    if len(entries) > MOST_FILES or sum(e.file_size for e in entries) > MOST_BYTES:
        raise ProjectError("That file is too large to be an ArtSuite project.")


def _belongs(name: str) -> bool:
    """Whether a file is part of a project, at a place where it may be unpacked."""
    if name in (PROJECT_FILE, STEPS_FILE):
        return True
    first, *rest = name.split("/")
    if first == "input" and len(rest) == 1:
        suffix = Path(rest[0]).suffix.lower()
        return is_safe_file_name(rest[0]) and suffix in IMAGE_EXTENSIONS
    if first != "output" or not rest:
        return False
    if len(rest) == 1:
        return rest[0] in (MANIFEST_FILE, ASSETS_FILE, PROMPTS_FILE)
    folder, *inside, file = rest
    if folder != "assets" or not re.fullmatch(r"[a-z0-9_]+\.(png|tres)", file):
        return False
    if inside and inside[0] not in ASSET_FOLDERS.values():
        return False
    return len(inside) <= 2 and all(re.fullmatch(r"[a-z0-9_]+", p) for p in inside)
