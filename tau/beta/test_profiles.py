"""Профиль источника: правила разбора дерева (ADR-0038, ADR-0039)."""

from __future__ import annotations

from pathlib import PurePosixPath

import pytest

from nu.alpha.public import DepthLevel, SourceProfile
from nu.beta.public.profiles import (
    axes_for,
    axis_names,
    depth_axes,
    is_excluded,
    kind_for,
    uncovered_suffixes,
    validate_profile,
)
from nu.iota.public import ProfileError

PROFILE = SourceProfile(
    name="video",
    source="filesystem",
    default_kind="object",
    exclude=("templates/**", "**/.cache/**", "README.md"),
    depth=(
        DepthLevel(axis="collection"),
        DepthLevel(axis="section", glob="[A-Z]*"),
        DepthLevel(axis="title"),
    ),
    kind_by_suffix={".mp4": "video", ".png": "image"},
    tags_axis="tags",
    links_axis="links",
)


def test_valid_profile_passes() -> None:
    validate_profile(PROFILE)


@pytest.mark.parametrize(
    ("profile", "message"),
    [
        (SourceProfile(name=" ", source="filesystem"), "пустое имя"),
        (SourceProfile(name="x", source=""), "не указан источник"),
        (SourceProfile(name="x", source="s", default_kind=""), "пустой default_kind"),
        (
            SourceProfile(name="x", source="s", depth=(DepthLevel(axis="a"), DepthLevel(axis="a"))),
            "встречается дважды",
        ),
        (
            SourceProfile(name="x", source="s", depth=(DepthLevel(axis="", glob="*"),)),
            "пустое имя оси",
        ),
        (
            SourceProfile(name="x", source="s", depth=(DepthLevel(axis="a", glob=" "),)),
            "пустой шаблон",
        ),
        (
            SourceProfile(name="x", source="s", kind_by_suffix={"mp4": "video"}),
            "начинаться с точки",
        ),
        (SourceProfile(name="x", source="s", kind_by_suffix={".mp4": " "}), "пустой kind"),
        (SourceProfile(name="x", source="s", exclude=(" ",)), "пустой шаблон в exclude"),
        (SourceProfile(name="x", source="s", tags_axis=""), "пустое имя оси"),
    ],
)
def test_invalid_profile_is_rejected(profile: SourceProfile, message: str) -> None:
    with pytest.raises(ProfileError, match=message):
        validate_profile(profile)


def test_exclude_is_anchored_at_source_root() -> None:
    assert is_excluded(PROFILE, PurePosixPath("templates/note.md"))
    assert is_excluded(PROFILE, PurePosixPath("vault/.cache/x.md"))
    assert is_excluded(PROFILE, PurePosixPath("README.md"))
    assert not is_excluded(PROFILE, PurePosixPath("vault/templates/note.md"))
    assert not is_excluded(PROFILE, PurePosixPath("collection/section/title.md"))


def test_kind_by_suffix_and_default() -> None:
    assert kind_for(PROFILE, ".MP4") == "video"
    assert kind_for(PROFILE, ".png") == "image"
    assert kind_for(PROFILE, ".txt") == "object"


def test_axes_follow_depth_and_report_extra_levels() -> None:
    facets, warnings = axes_for(PROFILE, ("noir", "VTA Night", "title"), where="a/b/c")
    assert facets == {"collection": ("noir",), "section": ("VTA Night",), "title": ("title",)}
    assert warnings == []

    facets, warnings = axes_for(PROFILE, ("noir", "vta", "title", "extra"), where="x")
    assert facets["section"] == ("vta",)
    assert any("не подходит под шаблон" in w for w in warnings)
    assert any("дерево глубже профиля" in w for w in warnings)


def test_missing_levels_are_sparse_not_warnings() -> None:
    facets, warnings = axes_for(PROFILE, ("only-level",))
    assert facets == {"collection": ("only-level",)}
    assert warnings == []


def test_report_helpers() -> None:
    assert depth_axes(PROFILE) == PROFILE.depth
    assert axis_names(PROFILE) == ("collection", "section", "title", "tags", "links")
    assert uncovered_suffixes(PROFILE, (".mp4", ".MKV", ".png")) == (".mkv",)
