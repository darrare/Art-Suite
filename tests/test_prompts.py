"""Tests for building Gemini prompts."""

from pathlib import Path

import pytest

from core.actions import ACTIONS, Action, own_action
from core.project import ArtStyle, Palette, Project
from core.prompts import (
    CHARACTERS,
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


def test_characters_are_kept_simple_enough_for_their_size(project: Project) -> None:
    for height, wanted in ((128, "about 12"), (64, "at most 8"), (512, "limited set")):
        project.asset_sizes["sprite"] = (height, height)
        for kind in CHARACTERS:
            text = suggest_type_text(project, kind)
            assert f"only {height} pixels tall" in text
            # The attached picture already settles how an animation looks.
            assert (wanted in text) == (kind is PromptType.CHARACTER)


def test_characters_are_seen_from_the_side(project: Project) -> None:
    prompt = build_prompt(project, PromptType.CHARACTER, "a knight")
    assert "facing right" in prompt and "from straight above" in prompt
    assert "straight on" not in prompt and "top left" not in prompt
    project.prompts.style.edit("Ink on paper.", suggest_style(project))
    assert "Ink on paper." in build_prompt(project, PromptType.CHARACTER, "a knight")


@pytest.mark.parametrize("action", ACTIONS, ids=lambda action: action.key)
def test_animation_describes_every_pose(project: Project, action: Action) -> None:
    prompt = build_prompt(project, PromptType.ANIMATION, "", action)
    count = action.columns * action.rows
    assert len(action.poses) == count == len(set(action.poses))
    assert f"Exactly {count} poses" in prompt
    assert f"{action.columns} columns and {action.rows} rows" in prompt
    assert f"\n{count}. {action.poses[-1]}" in prompt
    assert "attached picture" in prompt and SUBJECT_PLACEHOLDER not in prompt
    assert "4:3" in prompt and "1024x1024" not in prompt
    assert ("leads back into the first" in prompt) == action.loops
    assert action.loops or action.poses[0].startswith("Stands")


def test_animation_of_the_users_own_action(project: Project) -> None:
    action = own_action(" drinks a potion. ")
    prompt = build_prompt(project, PromptType.ANIMATION, "a knight.", action)
    assert "the character drinks a potion. Exactly 6 poses" in prompt
    assert "attached picture (a knight)." in prompt


def test_only_animations_mention_an_action(project: Project) -> None:
    for kind in PromptType:
        if kind is not PromptType.ANIMATION:
            assert "The action:" not in build_prompt(project, kind, "ore")
