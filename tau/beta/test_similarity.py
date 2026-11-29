"""Похожие объекты: разрешение источника в вектор и вызов порта (6.3)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from axislar_core.contracts import (
    EMBEDDING_ROLE,
    ArtifactRef,
    AxisDefinition,
    AxisKind,
    CategoricalValue,
    Entity,
    EntityId,
    FacetValue,
    IStorageEngine,
    Provenance,
    make_embedding_artifact,
    model_key,
)

from nu.beta.public.similarity import (
    SimilarityUnavailableError,
    similar_entity,
    similar_text,
)

PROVENANCE = Provenance(plugin="fake-embedder", version="1.0", at=datetime(2026, 1, 1, tzinfo=UTC))
MODEL = model_key(PROVENANCE)


def store() -> IStorageEngine:
    from axislar_core.contracts import build_core

    core = build_core()
    return core.storage


async def add_axis(storage: IStorageEngine) -> None:
    assert (
        await storage.add_axis(AxisDefinition(name="theme", kind=AxisKind.CATEGORICAL, multi=True))
        == []
    )


async def embed(
    storage: IStorageEngine,
    entity_id: str,
    values: tuple[float, ...],
    *,
    theme: str | None = None,
) -> None:
    artifact = make_embedding_artifact(values)
    assert await storage.put_artifact(artifact) == []
    reference = ArtifactRef(
        content_hash=artifact.content_hash,
        media_type=artifact.media_type,
        size=artifact.size,
        derived_by=PROVENANCE,
    )
    facets: dict[str, tuple[FacetValue, ...]] = (
        {"theme": (CategoricalValue(value=theme),)} if theme else {}
    )
    entity = Entity(
        id=EntityId(entity_id),
        kind="note",
        artifacts={EMBEDDING_ROLE: reference},
        facets=facets,
    )
    assert await storage.upsert(entity) == []


async def test_similar_entity_excludes_source_and_orders() -> None:
    storage = store()
    await add_axis(storage)
    await embed(storage, "src", (1.0, 0.0), theme="noir")
    await embed(storage, "near", (0.6, 0.8))
    await embed(storage, "far", (0.0, 1.0))

    hits = await similar_entity(storage, EntityId("src"), k=10)
    assert [hit.id for hit in hits] == [EntityId("near"), EntityId("far")]
    assert hits[0].score > hits[1].score

    assert [hit.id for hit in await similar_entity(storage, EntityId("src"), k=1)] == [
        EntityId("near")
    ]


async def test_similar_entity_reports_missing_embedding() -> None:
    storage = store()
    assert await storage.upsert(Entity(id=EntityId("plain"), kind="note")) == []
    with pytest.raises(SimilarityUnavailableError, match="embedding"):
        await similar_entity(storage, EntityId("plain"))


async def test_similar_entity_rejects_unknown_object() -> None:
    storage = store()
    with pytest.raises(SimilarityUnavailableError, match="не найден"):
        await similar_entity(storage, EntityId("nobody"))


async def test_similar_entity_uses_where_filter() -> None:
    storage = store()
    await add_axis(storage)
    await embed(storage, "src", (1.0, 0.0), theme="noir")
    await embed(storage, "dark", (0.9, 0.1), theme="noir")
    await embed(storage, "light", (1.0, 0.0), theme="day")

    from axislar_core.contracts import Filter, Operator, Query

    where = Query(all=(Filter(axis="theme", op=Operator.CONTAINS, values=("noir",)),))
    hits = await similar_entity(storage, EntityId("src"), where=where)
    assert [hit.id for hit in hits] == [EntityId("dark")]


async def test_similar_entity_requires_model_provenance() -> None:
    storage = store()
    artifact = make_embedding_artifact((1.0, 0.0))
    assert await storage.put_artifact(artifact) == []
    reference = ArtifactRef(
        content_hash=artifact.content_hash, media_type=artifact.media_type, size=artifact.size
    )
    entity = Entity(
        id=EntityId("no-provenance"), kind="note", artifacts={EMBEDDING_ROLE: reference}
    )
    assert await storage.upsert(entity) == []
    with pytest.raises(SimilarityUnavailableError, match="derived_by"):
        await similar_entity(storage, EntityId("no-provenance"))


class FakeEmbedder:
    """Анализатор-эмбеддер без внешних зависимостей: слова → измерения."""

    version = "1"

    def describe(self) -> str:
        return "fake embedder"

    def accepts(self, media_type: str) -> bool:
        return media_type.startswith("text/")

    def analyze(self, data: bytes, media_type: str) -> tuple[str, bytes, str]:
        from axislar_core.contracts import EMBEDDING_MEDIA_TYPE, encode_embedding

        words = set(data.decode("utf-8").casefold().split())
        vector = tuple(1.0 if word in words else 0.0 for word in ("noir", "city", "bread"))
        return EMBEDDING_ROLE, encode_embedding(vector), EMBEDDING_MEDIA_TYPE


async def test_similar_text_uses_analyzer_model() -> None:
    from axislar_core.contracts import encode_embedding, make_artifact

    storage = store()
    await add_axis(storage)
    embedder = FakeEmbedder()
    for entity_id, text in (("night", "noir city"), ("bakery", "bread")):
        role, data, media_type = embedder.analyze(text.encode(), "text/plain")
        assert role == EMBEDDING_ROLE
        expected = tuple(1.0 if w in text else 0.0 for w in ("noir", "city", "bread"))
        assert data == encode_embedding(expected)
        artifact = make_artifact(data, media_type)
        assert await storage.put_artifact(artifact) == []
        reference = ArtifactRef(
            content_hash=artifact.content_hash,
            media_type=artifact.media_type,
            size=artifact.size,
            derived_by=Provenance(
                plugin="fake", version=embedder.version, at=datetime(2026, 1, 1, tzinfo=UTC)
            ),
        )
        assert (
            await storage.upsert(
                Entity(id=EntityId(entity_id), kind="note", artifacts={EMBEDDING_ROLE: reference})
            )
            == []
        )

    hits = await similar_text(storage, "fake", embedder, "noir city", min_score=0.5)
    assert [hit.id for hit in hits] == [EntityId("night")]

    with pytest.raises(SimilarityUnavailableError, match="нет слов"):
        await similar_text(storage, "fake", embedder, "!!!")
