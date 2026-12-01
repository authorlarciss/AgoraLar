"""project.toml: дом профиля и режима проекта (ADR-0035 §2)."""

from __future__ import annotations

from pathlib import Path

import pytest

from nu.beta.public.settings import (
    LAYOUT,
    SettingsError,
    ensure_layout,
    load_settings,
    parse_settings,
    render_settings,
    save_settings,
    with_mode,
)
from nu.iota.public import parse_profile


def test_missing_file_gives_defaults(tmp_path: Path) -> None:
    settings = load_settings(tmp_path)
    assert settings.mode == "internal"
    assert settings.profile is None
    assert settings.plugins == {}


def test_round_trip_with_profile(tmp_path: Path) -> None:
    profile = parse_profile({"name": "video", "source": "filesystem", "text_axes": True})
    from nu.beta.public.settings import ProjectSettings

    settings = ProjectSettings(
        name="Архив", mode="viewer", profile=profile, plugins={"filesystem": {"root": "library"}}
    )
    save_settings(tmp_path, settings)
    loaded = load_settings(tmp_path)
    assert loaded.name == "Архив"
    assert loaded.mode == "viewer"
    assert loaded.profile is not None and loaded.profile.text_axes is True
    assert loaded.plugins["filesystem"]["root"] == "library"


def test_broken_values_are_rejected() -> None:
    with pytest.raises(SettingsError, match="mode"):
        parse_settings('[project]\nmode = "readonly"\n')
    with pytest.raises(SettingsError, match="name"):
        parse_settings('[project]\nname = ""\n')
    with pytest.raises(SettingsError, match="must be a table"):
        parse_settings("project = 1\n")
    with pytest.raises(SettingsError):
        parse_settings("broken = [\n")


def test_layout_is_created_once(tmp_path: Path) -> None:
    created = ensure_layout(tmp_path)
    assert {path.name for path in created} == {"notes", "blobs", "artifacts", "views", "trash"}
    assert ensure_layout(tmp_path) == (), "повторный вызов ничего не создаёт"
    assert (tmp_path / "media" / "blobs").is_dir()
    assert len(LAYOUT) == 5


def test_mode_switch() -> None:
    from nu.beta.public.settings import ProjectSettings

    settings = with_mode(ProjectSettings(), "viewer")
    assert settings.mode == "viewer"
    with pytest.raises(SettingsError):
        with_mode(settings, "nope")


def test_config_is_built_from_settings(tmp_path: Path) -> None:
    from nu.beta.public.settings import ProjectSettings

    settings = ProjectSettings(mode="viewer")
    config = settings.as_config(store="sqlite", data=tmp_path / "v.sqlite3")
    assert config.mode == "viewer"
    assert config.data == tmp_path / "v.sqlite3"


def test_render_contains_sections() -> None:
    from nu.beta.public.settings import ProjectSettings

    text = render_settings(ProjectSettings(name="X", plugins={"sqlite": {"path": "v"}}))
    assert "[project]" in text and "mode" in text and "[plugins.sqlite]" in text


def test_render_covers_value_kinds() -> None:
    from nu.beta.public.settings import ProjectSettings

    text = render_settings(
        ProjectSettings(
            plugins={"p": {"flag": True, "off": False, "count": 3, "rate": 1.5, "list": ["a", "b"]}}
        )
    )
    assert "flag = true" in text
    assert "off = false" in text
    assert "count = 3" in text
    assert "rate = 1.5" in text
    assert 'list = ["a", "b"]' in text


def test_broken_profile_section_is_reported() -> None:
    with pytest.raises(SettingsError, match="версия профиля"):
        parse_settings('[source_profile]\nname = "x"\nsource = "filesystem"\nversion = 99\n')


def test_load_reads_file(tmp_path: Path) -> None:
    (tmp_path / "project.toml").write_text('[project]\nmode = "viewer"\n', encoding="utf-8")
    assert load_settings(tmp_path).mode == "viewer"


def test_templates_are_parsed_from_settings() -> None:
    text = """[project]
mode = "internal"

[templates.note]
kind = "note"
title = "Заметка"
sections = ["Описание"]

[[templates.note.field]]
axis = "name"
kind = "text"
required = true
"""
    settings = parse_settings(text)
    template = settings.templates["note"]
    assert template.kind == "note"
    assert template.title == "Заметка"
    assert template.sections == ("Описание",)
    assert template.fields[0].name == "name"
    assert template.fields[0].required is True


def test_broken_templates_are_rejected() -> None:
    with pytest.raises(SettingsError, match="templates"):
        parse_settings("templates = 1\n")
    with pytest.raises(SettingsError, match="axis"):
        parse_settings('[[templates.note.field]]\nkind = "text"\n')
