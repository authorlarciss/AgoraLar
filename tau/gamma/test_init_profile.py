"""Профиль источника из шаблона `init` и мастера (ADR-0038, ADR-0039)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from nu.gamma._internal.cli import main
from nu.iota.public import load_config
from nu.iota.public.templates import available_templates, load_template
from nu.psi.contracts.beta import setup_state, validate_profile


def run_in(cwd: Path, *argv: str) -> int:
    previous = Path.cwd()
    os.chdir(cwd)
    try:
        return main(list(argv))
    finally:
        os.chdir(previous)


@pytest.mark.parametrize("name", [t.name for t in available_templates()])
def test_every_template_has_a_valid_profile(name: str) -> None:
    template = load_template(name)
    assert template.profile is not None, "шаблон обязан нести профиль источника"
    validate_profile(template.profile)
    assert template.profile.source in template.plugins, "профиль и плагины должны совпадать"


def test_init_writes_profile_into_config(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_in(tmp_path, "init", "--local", "--template", "obsidian-vault") == 0
    out = capsys.readouterr().out
    assert "profile obsidian-notes (markdown)" in out

    config = load_config(tmp_path / "agoralar.toml")
    assert config.profile is not None
    assert config.profile.name == "obsidian-notes"
    assert ".obsidian/**" in config.profile.exclude
    assert config.plugins["markdown"]["root"] == "vault"


def test_init_list_shows_profiles(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run_in(tmp_path, "init", "--list") == 0
    out = capsys.readouterr().out
    assert "профиль obsidian-notes" in out
    assert "профиль video-archive" in out
    assert "профиль skill-tree" in out


def test_repeat_init_adds_profile_without_touching_rest(tmp_path: Path) -> None:
    assert run_in(tmp_path, "init", "--local", "--template", "video-archive") == 0
    target = tmp_path / "agoralar.toml"
    target.write_text(
        'store = "sqlite"\n\n[plugins.filesystem]\nroot = "library"\n'
        'source_id = "library"\nlevels = ["collection", "section", "title"]\n',
        encoding="utf-8",
    )

    assert run_in(tmp_path, "init", "--local", "--template", "video-archive", "--force") == 0
    config = load_config(target)
    assert config.profile is not None
    assert config.profile.name == "video-archive"
    assert config.plugins["filesystem"]["levels"] == ["collection", "section", "title"]


def test_setup_cards_and_preview_carry_profile(tmp_path: Path) -> None:
    exists, cards = setup_state(tmp_path)
    assert not exists
    by_name = {card.name: card for card in cards}
    assert by_name["skill-tree"].profile == "skill-tree"
