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

from nu.alpha.public import DepthLevel, SourceProfile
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
