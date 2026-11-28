"""Экстрактор: байты → факты с `owners=analysis` (6.1)."""

from __future__ import annotations

from collections.abc import Mapping

import pytest
from axislar_core.contracts import (
    ArtifactRef,
    AxisDefinition,
    AxisKind,
    Entity,
    EntityId,
    FacetOwner,
    IStorageEngine,
    ScalarDefinition,
    build_core,
    make_artifact,
)

from nu.psi.contracts.beta import extract_facts


class FakeExtractor:
    """Подменяет ffprobe: возвращает заданные факты."""

    version = "9.9.9"

    def __init__(
        self, facts: Mapping[str, object], media_types: tuple[str, ...] = ("video/",)
    ) -> None:
        self._facts = facts
        self._media_types = media_types

    def describe(self) -> str:
        return "fake extractor"

    def accepts(self, media_type: str) -> bool:
        return any(media_type.startswith(item) for item in self._media_types)

    def extract(self, data: bytes, media_type: str) -> Mapping[str, object]:
        assert data, "экстрактор получает байты артефакта"
        return self._facts


async def storage_and_entity() -> tuple[IStorageEngine, EntityId]:
    engine = build_core().storage
    assert await engine.add_axis(AxisDefinition(name="duration", kind=AxisKind.MEASURABLE)) == []
    assert await engine.add_axis(AxisDefinition(name="codec", kind=AxisKind.CATEGORICAL)) == []
    assert await engine.add_scalar(ScalarDefinition(name="resolution")) == []
    artifact = make_artifact(b"\x00\x00\x00\x18ftypmp42", "video/mp4")
    assert await engine.put_artifact(artifact) == []
    entity = Entity(
        id=EntityId("v-1"),
        kind="video",
        artifacts={
            "media": ArtifactRef(
                content_hash=artifact.content_hash,
                media_type=artifact.media_type,
                size=artifact.size,
            )
        },
    )
    assert await engine.upsert(entity) == []
    return engine, EntityId("v-1")


async def test_facts_become_analysis_facets_and_scalars() -> None:
    engine, entity_id = await storage_and_entity()
    extractor = FakeExtractor({"duration": 123.4, "codec": "h264", "resolution": "1920x1080"})

    result = await extract_facts(engine, entity_id, extractor, plugin_name="ffprobe")

    assert result.applied == ("duration", "codec", "resolution")
    stored = await engine.get(entity_id)
    assert stored is not None
    assert stored.rev == 2
    from axislar_core.contracts import CategoricalValue, MeasurableValue

    duration = stored.facets["duration"][0]
    assert isinstance(duration, MeasurableValue) and duration.value == 123.4
    codec = stored.facets["codec"][0]
    assert isinstance(codec, CategoricalValue) and codec.value == "h264"
    assert stored.scalars["resolution"] == "1920x1080"
    assert stored.owners["duration"] is FacetOwner.ANALYSIS
    assert stored.owners["codec"] is FacetOwner.ANALYSIS
    provenance = stored.derived_by["duration"]
    assert provenance.plugin == "ffprobe"
    assert provenance.version == "9.9.9"


async def test_unknown_and_mistyped_facts_are_reported_not_written() -> None:
    engine, entity_id = await storage_and_entity()
    extractor = FakeExtractor({"mystery": "x", "duration": "не число"})

    result = await extract_facts(engine, entity_id, extractor)

    assert result.applied == ()
    reasons = dict(result.skipped)
    assert "нет такой оси" in reasons["mystery"]
    assert "не подходит" in reasons["duration"]
    stored = await engine.get(entity_id)
    assert stored is not None and stored.rev == 1, "ничего не записано"


async def test_extractor_needs_an_accepted_artifact() -> None:
    engine, entity_id = await storage_and_entity()
    extractor = FakeExtractor({"duration": 1.0}, media_types=("image/",))

    with pytest.raises(ValueError, match="no artifact"):
        await extract_facts(engine, entity_id, extractor)


async def test_extract_unknown_object_fails_loudly() -> None:
    engine, _ = await storage_and_entity()
    with pytest.raises(ValueError, match="not found"):
        await extract_facts(engine, EntityId("ghost"), FakeExtractor({}))
