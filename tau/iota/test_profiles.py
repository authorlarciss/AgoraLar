"""Профиль источника: разбор и рендер TOML (ADR-0038, ADR-0039)."""

from __future__ import annotations

import tomllib

import pytest

from nu.alpha.public import DepthLevel, SourceProfile
from nu.iota.public.profiles import ProfileError, parse_profile, render_profile


def sample_table() -> dict[str, object]:
    return {
        "name": "obsidian-notes",
        "source": "markdown",
        "default_kind": "note",
        "exclude": [".obsidian/**", "**/templates/**"],
        "tags_axis": "tags",
        "links_axis": "links",
        "depth": [{"axis": "folder", "glob": "*"}, "zone"],
        "kind_by_suffix": {".md": "note", ".canvas": "canvas"},
    }


def test_parse_full_profile() -> None:
    profile = parse_profile(sample_table(), origin="test")
    assert profile.name == "obsidian-notes"
    assert profile.source == "markdown"
    assert profile.default_kind == "note"
    assert profile.exclude == (".obsidian/**", "**/templates/**")
    assert profile.depth == (DepthLevel(axis="folder"), DepthLevel(axis="zone"))
    assert profile.kind_by_suffix[".md"] == "note"
    assert profile.tags_axis == "tags"
    assert profile.links_axis == "links"


def test_parse_minimal_profile_uses_defaults() -> None:
    profile = parse_profile({"name": "video", "source": "filesystem"})
    assert profile.default_kind == "object"
    assert profile.exclude == ()
    assert profile.depth == ()
    assert profile.kind_by_suffix == {}
    assert profile.tags_axis is None


def test_parse_rejects_unknown_field() -> None:
    table = sample_table()
    table["deapth"] = ["typo"]
    with pytest.raises(ProfileError, match="неизвестные поля"):
        parse_profile(table)


def test_parse_rejects_unsupported_version() -> None:
    table = sample_table()
    table["version"] = 99
    with pytest.raises(ProfileError, match="версия профиля"):
        parse_profile(table)


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        ({"name": ""}, "непустой строкой"),
        ({"source": 42}, "непустой строкой"),
        ({"exclude": "templates/**"}, "массивом строк"),
        ({"exclude": [""]}, "только непустые строки"),
        ({"depth": "folder"}, "массивом таблиц"),
        ({"depth": [{"axis": ""}]}, "непустой строкой"),
        ({"kind_by_suffix": {"md": "note"}}, "должен начинаться с точки"),
        ({"kind_by_suffix": {".md": ""}}, "непустой строкой"),
        ({"tags_axis": ""}, "непустой строкой или отсутствовать"),
    ],
)
def test_parse_errors(mutation: dict[str, object], message: str) -> None:
    table = sample_table()
    table.update(mutation)
    with pytest.raises(ProfileError, match=message):
        parse_profile(table)


def test_render_round_trip_is_valid_toml() -> None:
    profile = parse_profile(sample_table())
    text = render_profile(profile)
    parsed = tomllib.loads(text)["source_profile"]
    assert parsed["name"] == profile.name
    assert parsed["exclude"] == list(profile.exclude)
    assert parsed["kind_by_suffix"] == dict(profile.kind_by_suffix)
    assert parsed["depth"] == [{"axis": "folder"}, {"axis": "zone"}]
    assert parse_profile(parsed) == profile


def test_render_minimal_profile() -> None:
    profile = SourceProfile(name="plain", source="filesystem")
    text = render_profile(profile)
    parsed = tomllib.loads(text)["source_profile"]
    assert parsed == {
        "version": 1,
        "name": "plain",
        "source": "filesystem",
        "default_kind": "object",
    }
