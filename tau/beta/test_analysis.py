"""Анализ одного объекта: статусы, запись, провенанс, отказы (6.5)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from axislar_core.contracts import (
    EMBEDDING_MEDIA_TYPE,
    EMBEDDING_ROLE,
    ArtifactRef,
    Entity,
    EntityId,
    IStorageEngine,
    Provenance,
    build_core,
    encode_embedding,
    make_artifact,
)

from nu.beta.public.analysis import (
    AnalyzeStatus,
    AnalyzeWriteError,
    analyze_entity,
)


class FakeTextAnalyzer:
    version = "1"

    def describe(self) -> str:
        return "fake-text"

    def accepts(self, media_type: str) -> bool:
        return media_type.startswith("text/")

    def analyze(self, data: bytes, media_type: str) -> tuple[str, bytes, str]:
        del data, media_type
        return EMBEDDING_ROLE, encode_embedding((1.0, 0.0)), EMBEDDING_MEDIA_TYPE


class FakeImageAnalyzer:
    version = "1"

    def describe(self) -> str:
        return "fake-image"

    def accepts(self, media_type: str) -> bool:
        return media_type.startswith("image/")

    def analyze(self, data: bytes, media_type: str) -> tuple[str, bytes, str]:
        del data, media_type
        raise AssertionError("image analyzer is not used in this test")


PROVENANCE = Provenance(plugin="seed", version="1", at=datetime(2026, 1, 1, tzinfo=UTC))


class BadAnalyzer:
    version = "1"

    def describe(self) -> str:
        return "bad"

    def accepts(self, media_type: str) -> bool:
        return True

    def analyze(self, data: bytes, media_type: str) -> tuple[str, bytes, str]:
        del data, media_type
        return "", b"", ""


def storage() -> IStorageEngine:
    return build_core().storage


async def seed_text(engine: IStorageEngine, entity_id: str = "note") -> None:
    artifact = make_artifact(b"noir city", "text/plain")
    assert await engine.put_artifact(artifact) == []
    entity = Entity(
        id=EntityId(entity_id),
        kind="note",
        artifacts={
            "body": ArtifactRef(
                content_hash=artifact.content_hash,
                media_type=artifact.media_type,
                size=artifact.size,
            )
        },
    )
    assert await engine.upsert(entity) == []


async def test_missing_entity_and_missing_input() -> None:
    engine = storage()
    missing = await analyze_entity(
        engine,
        EntityId("nobody"),
        FakeTextAnalyzer(),
        plugin_name="hashing",
        input_role="body",
    )
    assert missing.status is AnalyzeStatus.MISSING_INPUT

    assert await engine.upsert(Entity(id=EntityId("plain"), kind="note")) == []
    no_role = await analyze_entity(
        engine, EntityId("plain"), FakeTextAnalyzer(), plugin_name="hashing", input_role="body"
    )
    assert no_role.status is AnalyzeStatus.MISSING_INPUT


async def test_wrong_media_type_is_not_an_error() -> None:
    engine = storage()
    await seed_text(engine)
    result = await analyze_entity(
        engine,
        EntityId("note"),
        FakeImageAnalyzer(),
        plugin_name="image",
        input_role="body",
    )
    assert result.status is AnalyzeStatus.WRONG_TYPE


async def test_missing_artifact_bytes_are_reported() -> None:
    engine = storage()
    absent = ArtifactRef(
        content_hash="a" * 64, media_type="text/plain", size=3, derived_by=PROVENANCE
    )
    assert await engine.adopt_artifact(absent) == []
    assert (
        await engine.upsert(Entity(id=EntityId("ghost"), kind="note", artifacts={"body": absent}))
        == []
    )

    result = await analyze_entity(
        engine, EntityId("ghost"), FakeTextAnalyzer(), plugin_name="hashing", input_role="body"
    )
    assert result.status is AnalyzeStatus.MISSING_ARTIFACT


async def test_analyze_writes_artifact_and_provenance() -> None:
    engine = storage()
    await seed_text(engine)
    at = datetime(2026, 2, 2, tzinfo=UTC)
    result = await analyze_entity(
        engine,
        EntityId("note"),
        FakeTextAnalyzer(),
        plugin_name="hashing",
        input_role="body",
        at=at,
    )
    assert result.status is AnalyzeStatus.ANALYZED
    assert result.artifact is not None and result.role == EMBEDDING_ROLE
    assert result.artifact.media_type == EMBEDDING_MEDIA_TYPE

    stored = await engine.get(EntityId("note"))
    assert stored is not None
    reference = stored.artifacts[EMBEDDING_ROLE]
    assert reference.derived_by == Provenance(plugin="hashing", version="1", at=at)

    again = await analyze_entity(
        engine,
        EntityId("note"),
        FakeTextAnalyzer(),
        plugin_name="hashing",
        input_role="body",
        output_role=EMBEDDING_ROLE,
    )
    assert again.status is AnalyzeStatus.UP_TO_DATE

    forced = await analyze_entity(
        engine,
        EntityId("note"),
        FakeTextAnalyzer(),
        plugin_name="hashing",
        input_role="body",
        output_role=EMBEDDING_ROLE,
        force=True,
    )
    assert forced.status is AnalyzeStatus.ANALYZED


async def test_dry_run_does_not_write() -> None:
    engine = storage()
    await seed_text(engine)
    result = await analyze_entity(
        engine,
        EntityId("note"),
        FakeTextAnalyzer(),
        plugin_name="hashing",
        input_role="body",
        apply=False,
    )
    assert result.status is AnalyzeStatus.ANALYZED and result.artifact is not None
    stored = await engine.get(EntityId("note"))
    assert stored is not None and EMBEDDING_ROLE not in stored.artifacts


async def test_invalid_analyzer_result_is_rejected() -> None:
    engine = storage()
    await seed_text(engine)
    with pytest.raises(ValueError, match="invalid result"):
        await analyze_entity(
            engine, EntityId("note"), BadAnalyzer(), plugin_name="bad", input_role="body"
        )


async def test_write_errors_are_raised() -> None:
    engine = storage()
    await seed_text(engine)

    class FailingStore:
        """Обёртка, у которой запись артефакта отвергается доменом."""

        def __init__(self, inner: IStorageEngine) -> None:
            self.inner = inner

        def __getattr__(self, name: str) -> object:
            return getattr(self.inner, name)

        async def put_artifact(self, artifact: object) -> list[object]:
            del artifact
            from axislar_core.contracts import DomainError, ErrorCode

            return [DomainError(code=ErrorCode.ARTIFACT_IN_USE, detail="full")]

    broken = FailingStore(engine)
    with pytest.raises(AnalyzeWriteError):
        await analyze_entity(
            broken,  # type: ignore[arg-type]
            EntityId("note"),
            FakeTextAnalyzer(),
            plugin_name="hashing",
            input_role="body",
        )


async def test_embedding_bytes_match_the_format() -> None:
    from axislar_core.contracts import decode_embedding

    engine = storage()
    await seed_text(engine)
    result = await analyze_entity(
        engine, EntityId("note"), FakeTextAnalyzer(), plugin_name="hashing", input_role="body"
    )
    assert result.artifact is not None
    assert decode_embedding(result.artifact.data) == pytest.approx((1.0, 0.0))
