"""Профиль поверх источника: фильтр, kind, оси и отчёт (ADR-0038/0039)."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from axislar_core.contracts import (
    CategoricalValue,
    Entity,
    EntityId,
    IEntitySource,
    Origin,
)

from nu.alpha.public import DepthLevel, ExtraLevel, SourceProfile, ZoneProfile
from nu.beta.public.sources import ProfiledSource

PROFILE = SourceProfile(
    name="notes",
    source="markdown",
    default_kind="note",
    exclude=("templates/**", ".obsidian/**"),
    depth=(DepthLevel(axis="folder"), DepthLevel(axis="section")),
    kind_by_suffix={".canvas": "canvas"},
)


class FakeSource(IEntitySource):
    """Источник-заглушка: отдаёт заранее заданные объекты."""

    def __init__(self, keys: list[str]) -> None:
        self.keys = keys
        self.warnings: list[str] = []

    def describe(self) -> str:
        return "fake:vault"

    async def scan(self) -> AsyncIterator[Entity]:
        for index, key in enumerate(self.keys):
            yield Entity(
                id=EntityId(f"e-{index}"),
                kind="object",
                origin=Origin(source_id="s", key=key, content_hash="0" * 64, hash_algo="sha256"),
            )


async def collect(source: ProfiledSource) -> list[Entity]:
    return [entity async for entity in source.scan()]


async def test_exclude_and_kind_and_axes() -> None:
    source = ProfiledSource(
        FakeSource(["notes/x.md", "templates/tpl.md", "notes/a.canvas"]), PROFILE
    )
    entities = await collect(source)
    assert [entity.origin.key for entity in entities if entity.origin] == [
        "notes/x.md",
        "notes/a.canvas",
    ]
    first = entities[0]
    assert first.kind == "note"
    folder = first.facets["folder"][0]
    assert isinstance(folder, CategoricalValue)
    assert folder.value == "notes"
    assert "section" not in first.facets
    assert entities[1].kind == "canvas"
    assert source.report.scanned == 2
    assert source.report.excluded == 1
    assert source.report.by_kind == {"canvas": 1, "note": 1}
    assert "профиль notes" in source.describe()


async def test_report_explains_unrecognized_depth() -> None:
    source = ProfiledSource(FakeSource(["a/b/c/x.md"]), PROFILE)
    entities = await collect(source)
    assert len(entities) == 1
    assert any("дерево глубже профиля" in warning for warning in source.report.warnings)
    assert "предупреждений 1" in source.report.summary()
    assert source.report.as_dict()["excluded"] == 0


async def test_entity_without_origin_is_kept() -> None:
    class Originless(IEntitySource):
        def describe(self) -> str:
            return "originless"

        async def scan(self) -> AsyncIterator[Entity]:
            yield Entity(id=EntityId("e-1"), kind="object")

    source = ProfiledSource(Originless(), PROFILE)
    entities = await collect(source)
    assert len(entities) == 1
    assert entities[0].kind == "note"
    assert source.report.by_kind == {"note": 1}


@pytest.mark.parametrize("key", ["templates/tpl.md", ".obsidian/workspace.json"])
async def test_excluded_paths_do_not_reach_yield(key: str) -> None:
    source = ProfiledSource(FakeSource([key]), PROFILE)
    assert await collect(source) == []
    assert source.report.excluded == 1


ZONED = SourceProfile(
    name="zoned",
    source="markdown",
    default_kind="note",
    depth=(DepthLevel(axis="folder"),),
    zones=(
        ZoneProfile(
            matches=("Characters/*",),
            depth=(DepthLevel(axis="team"),),
            exclude=("Characters/*/drafts/**",),
            kind="character-note",
            extra=ExtraLevel(axis="character"),
        ),
    ),
)


async def test_zone_overrides_depth_kind_and_exclude() -> None:
    source = ProfiledSource(
        FakeSource(
            [
                "Characters/team-a/alpha.md",
                "Characters/team-a/chars/hero.md",
                "Characters/team-a/drafts/skip.md",
                "Worlds/planet-1/x.md",
            ]
        ),
        ZONED,
    )
    entities = await collect(source)
    keys = [entity.origin.key for entity in entities if entity.origin]
    assert keys == [
        "Characters/team-a/alpha.md",
        "Characters/team-a/chars/hero.md",
        "Worlds/planet-1/x.md",
    ]
    by_key = {entity.origin.key: entity for entity in entities if entity.origin}
    inside = by_key["Characters/team-a/alpha.md"]
    assert inside.kind == "character-note"
    team = inside.facets["team"][0]
    assert isinstance(team, CategoricalValue) and team.value == "team-a"
    outside = by_key["Worlds/planet-1/x.md"]
    assert outside.kind == "note"
    assert source.report.extra == {"character": 1}
    assert "доп. оси: character=1" in source.report.summary()


async def test_extra_axis_only_for_objects_that_have_it() -> None:
    source = ProfiledSource(
        FakeSource(["Characters/team-a/chars/hero.md", "Characters/team-a/plain.md"]), ZONED
    )
    entities = await collect(source)
    by_key = {entity.origin.key: entity for entity in entities if entity.origin}
    character = by_key["Characters/team-a/chars/hero.md"].facets["character"][0]
    assert isinstance(character, CategoricalValue) and character.value == "chars"
    assert "character" not in by_key["Characters/team-a/plain.md"].facets, (
        "редкий уровень не материализуется"
    )


async def test_one_zone_covers_several_branches() -> None:
    profile = SourceProfile(
        name="two-branches",
        source="markdown",
        default_kind="note",
        zones=(
            ZoneProfile(
                matches=("Characters/*", "Worlds/*"),
                depth=(DepthLevel(axis="group"),),
                kind="entity-note",
            ),
        ),
    )
    source = ProfiledSource(FakeSource(["Characters/team-a/x.md", "Worlds/planet-1/y.md"]), profile)
    entities = await collect(source)
    for entity in entities:
        assert entity.kind == "entity-note"
        assert isinstance(entity.facets["group"][0], CategoricalValue)


async def test_most_specific_zone_wins() -> None:
    profile = SourceProfile(
        name="nested-zones",
        source="markdown",
        zones=(
            ZoneProfile(matches=("Characters/*",), depth=(DepthLevel(axis="team"),)),
            ZoneProfile(matches=("Characters/team-a",), depth=(DepthLevel(axis="character"),)),
        ),
    )
    source = ProfiledSource(FakeSource(["Characters/team-a/chars/hero.md"]), profile)
    entities = await collect(source)
    assert isinstance(entities[0].facets["character"][0], CategoricalValue), (
        "выигрывает зона с более длинным фиксированным префиксом"
    )
