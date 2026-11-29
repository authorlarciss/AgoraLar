"""Близость: отказы без порта, модели, байтов и формата (6.3)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import cast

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
)

from nu.beta.public.similarity import (
    SimilarityUnavailableError,
    similar_entity,
    similar_text,
)


class FakeTextEmbedder:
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


class WrongRoleAnalyzer:
    version = "1"

    def describe(self) -> str:
        return "wrong-role"

    def accepts(self, media_type: str) -> bool:
        return True

    def analyze(self, data: bytes, media_type: str) -> tuple[str, bytes, str]:
        del data, media_type
        return "preview", b"bytes", "text/plain"


class BrokenBytesAnalyzer:
    version = "1"

    def describe(self) -> str:
        return "broken-bytes"

    def accepts(self, media_type: str) -> bool:
        return True

    def analyze(self, data: bytes, media_type: str) -> tuple[str, bytes, str]:
        del data, media_type
        return EMBEDDING_ROLE, b"123", "application/vnd.axislar.embedding+float32"


def store() -> IStorageEngine:
    return build_core().storage


async def test_without_port_both_paths_fail() -> None:
    fake = cast(IStorageEngine, object())
    with pytest.raises(SimilarityUnavailableError, match="не умеет близость"):
        await similar_entity(fake, EntityId("x"))
    with pytest.raises(SimilarityUnavailableError, match="не умеет близость"):
        await similar_text(fake, "hashing", FakeTextEmbedder(), "text")


async def test_text_requires_text_analyzer() -> None:
    engine = store()
    with pytest.raises(SimilarityUnavailableError, match="не принимает текст"):
        await similar_text(engine, "image", FakeImageAnalyzer(), "text")


async def test_text_requires_embedding_result() -> None:
    engine = store()
    with pytest.raises(SimilarityUnavailableError, match="не эмбеддер"):
        await similar_text(engine, "wrong", WrongRoleAnalyzer(), "text")


async def test_broken_embedding_bytes_are_an_error() -> None:
    engine = store()
    with pytest.raises(ValueError, match="multiple of 4"):
        await similar_text(engine, "broken", BrokenBytesAnalyzer(), "text")


async def test_entity_embedding_without_bytes_is_reported() -> None:
    engine = store()
    provenance = Provenance(plugin="fake", version="1", at=datetime(2026, 1, 1, tzinfo=UTC))
    adopted = ArtifactRef(
        content_hash="b" * 64,
        media_type="application/vnd.axislar.embedding+float32",
        size=8,
        derived_by=provenance,
    )
    assert await engine.adopt_artifact(adopted) == []
    assert (
        await engine.upsert(
            Entity(id=EntityId("ghost"), kind="note", artifacts={EMBEDDING_ROLE: adopted})
        )
        == []
    )

    with pytest.raises(SimilarityUnavailableError, match="отсутствуют"):
        await similar_entity(engine, EntityId("ghost"))
