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
        "version": 2,
        "name": "plain",
        "source": "filesystem",
        "default_kind": "object",
    }


def test_zones_are_parsed_and_version_one_is_accepted() -> None:
    table = {
        "version": 1,
        "name": "notes",
        "source": "markdown",
        "zone": [
            {
                "match": "Characters/*",
                "kind": "character-note",
                "strip_codes": False,
                "depth": [{"axis": "team"}],
                "extra": {"axis": "character", "offset": 0},
            }
        ],
    }
    profile = parse_profile(table)
    zone = profile.zones[0]
    assert zone.matches == ("Characters/*",)
    assert zone.kind == "character-note"
    assert zone.strip_codes is False
    assert zone.extra is not None and zone.extra.axis == "character"

    restored = tomllib.loads(render_profile(profile))["source_profile"]
    assert restored["version"] == 2, "рендер всегда пишет текущую версию"
    assert restored["zone"][0]["match"] == "Characters/*"


def test_zone_errors_are_reported() -> None:
    base = {"name": "n", "source": "markdown"}
    with pytest.raises(ProfileError, match="массивом таблиц"):
        parse_profile({**base, "zone": "Characters/*"})
    with pytest.raises(ProfileError, match="match"):
        parse_profile({**base, "zone": [{"depth": []}]})
    with pytest.raises(ProfileError, match="неизвестные поля"):
        parse_profile({**base, "zone": [{"match": "a", "deep": True}]})
    with pytest.raises(ProfileError, match="offset"):
        parse_profile({**base, "zone": [{"match": "a", "extra": {"axis": "x", "offset": -1}}]})


def test_code_axes_are_parsed_and_rendered() -> None:
    profile = parse_profile(
        {
            "name": "video",
            "source": "filesystem",
            "code_axes": {"VTA": {"type": "video", "purpose": "treat"}},
        }
    )
    assert profile.code_axes["VTA"]["purpose"] == "treat"
    restored = tomllib.loads(render_profile(profile))["source_profile"]
    assert restored["code_axes"]["VTA"]["type"] == "video"


@pytest.mark.parametrize(
    "code_axes",
    [
        {"VTA": {}},
        {"": {"type": "video"}},
        {"VTA": {"type": ""}},
        "VTA=video",
    ],
)
def test_broken_code_axes_are_reported(code_axes: object) -> None:
    with pytest.raises(ProfileError):
        parse_profile({"name": "v", "source": "filesystem", "code_axes": code_axes})


def test_text_axes_flag_round_trip() -> None:
    profile = parse_profile({"name": "v", "source": "filesystem", "text_axes": True})
    assert profile.text_axes is True
    rendered = tomllib.loads(render_profile(profile))["source_profile"]
    assert rendered["text_axes"] is True
    assert parse_profile({"name": "v", "source": "filesystem"}).text_axes is False
