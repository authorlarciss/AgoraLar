"""Секция `[source_profile]` в конфиге проекта (ADR-0039)."""

from __future__ import annotations

import pytest

from nu.iota.public.config import ConfigError, parse_config, render_config

CONFIG = """
store = "sqlite"
data = "./vault.sqlite3"

[source_profile]
name = "notes"
source = "markdown"
default_kind = "note"
exclude = [".obsidian/**"]
tags_axis = "tags"

[source_profile.kind_by_suffix]
".canvas" = "canvas"

[[source_profile.depth]]
axis = "folder"
"""


def test_profile_is_parsed_from_config() -> None:
    config = parse_config(CONFIG)
    assert config.profile is not None
    assert config.profile.name == "notes"
    assert config.profile.source == "markdown"
    assert config.profile.exclude == (".obsidian/**",)
    assert config.profile.kind_by_suffix[".canvas"] == "canvas"
    assert config.profile.depth[0].axis == "folder"
    assert config.profile.tags_axis == "tags"


def test_config_without_profile_has_none() -> None:
    assert parse_config('store = "sqlite"').profile is None


def test_render_round_trips_profile() -> None:
    config = parse_config(CONFIG)
    again = parse_config(render_config(config))
    assert again.profile == config.profile
    assert again.store == config.store
    assert again.data == config.data


@pytest.mark.parametrize(
    "section",
    [
        "source_profile = 1",
        '[source_profile]\nsource = "markdown"',
        '[source_profile]\nname = "x"\nsource = "markdown"\ndeapth = []',
    ],
)
def test_broken_profile_section_is_reported(section: str) -> None:
    with pytest.raises(ConfigError):
        parse_config(section)
