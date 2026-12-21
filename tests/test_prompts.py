"""Tests for building Gemini prompts."""

from pathlib import Path

import pytest

from core.project import ArtStyle, Palette, Project
from core.prompts import (
    SUBJECT_PLACEHOLDER,
    PromptType,
    Wording,
    build_prompt,
    style_text,
    suggest_style,
    suggest_type_text,
)


@pytest.fixture
def project(tmp_path: Path) -> Project:
    return Project(folder=tmp_path, name="Test")


def test_prompt_contains_every_part(project: Project) -> None:
    project.prompts.mood = "fantasy rpg"
    prompt = build_prompt(project, PromptType.ICON, " a copper ore chunk. ")
    assert "a copper ore chunk." in prompt
    assert "fantasy rpg" in prompt
    assert suggest_type_text(project, PromptType.ICON) in prompt
    assert suggest_style(project) in prompt
    assert "magenta (#FF00FF)" in prompt
    assert "No cast shadow, text, watermark" in prompt


def test_empty_subject_uses_placeholder(project: Project) -> None:
    assert SUBJECT_PLACEHOLDER in build_prompt(project, PromptType.ICON, "  ")


def test_tiles_do_not_ask_for_a_background(project: Project) -> None:
    assert "background" not in build_prompt(project, PromptType.TILE, "grass").lower()


def test_transparent_background_can_be_requested(project: Project) -> None:
    project.prompts.background = "transparent"
    prompt = build_prompt(project, PromptType.ICON, "ring")
    assert "real alpha channel" in prompt
    assert "#" not in prompt


def test_small_sizes_ask_for_bold_shapes(project: Project) -> None:
    project.asset_sizes["icon"] = (32, 32)
    for kind in (PromptType.ICON, PromptType.SHEET):
        assert "32x32 pixels, so use bold" in suggest_type_text(project, kind)
    project.asset_sizes["icon"] = (256, 256)
    assert "bold" not in suggest_type_text(project, PromptType.ICON)


def test_style_follows_settings(project: Project) -> None:
    assert "Hand-painted" in suggest_style(project)
    project.art_style = ArtStyle.PIXEL
    project.palette = Palette(16)
    assert "Pixel art" in suggest_style(project)
    assert "no more than 16 colours" in suggest_style(project)
    project.palette = Palette(None, ["#112233"])
    assert "only these colours: #112233" in suggest_style(project)


def test_unedited_text_follows_settings_but_edits_are_kept(project: Project) -> None:
    before = suggest_style(project)
    project.prompts.style.edit("my own words", before)
    project.prompts.mood = "gloomy"
    after = suggest_style(project)

    assert style_text(project) == "my own words"
    assert project.prompts.style.has_new_suggestion(after)

    project.prompts.style.edit("my own words, changed", after)
    assert project.prompts.style.has_new_suggestion(after)  # still on offer

    project.prompts.style.keep(after)
    assert not project.prompts.style.has_new_suggestion(after)
    assert style_text(project) == "my own words, changed"

    project.prompts.style.restore()
    assert style_text(project) == after


def test_typing_the_suggestion_back_undoes_the_edit() -> None:
    wording = Wording()
    wording.edit("mine", "suggested")
    wording.edit("suggested", "suggested")
    assert wording == Wording()


def test_wording_can_be_cleared(project: Project) -> None:
    project.prompts.style.edit("", suggest_style(project))
    assert style_text(project) == ""
    assert "\n\n\n" not in build_prompt(project, PromptType.ICON, "ore")
