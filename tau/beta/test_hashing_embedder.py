"""Встроенный hashing-эмбеддер: формат, детерминизм, порядок близости."""

from __future__ import annotations

import math
import struct

from nu.beta.public.embeddings import (
    MEDIA_TYPE,
    ROLE,
    VERSION,
    HashingEmbedder,
    create_hashing_embedder,
    hashing_manifest,
)
from nu.psi.contracts.alpha import PluginKind


def test_manifest_is_plain_data() -> None:
    manifest = hashing_manifest()
    assert manifest.name == "hashing"
    assert manifest.kind is PluginKind.ANALYZER
    assert manifest.requires_contract == ">=7,<8"


def test_factory_reads_dims() -> None:
    assert create_hashing_embedder({}).dims == 256
    assert create_hashing_embedder({"dims": 64}).dims == 64


def test_accepts_text_only() -> None:
    embedder = HashingEmbedder()
    assert embedder.accepts("text/plain")
    assert embedder.accepts("text/markdown")
    assert not embedder.accepts("video/mp4")


def test_encode_is_float32_little_endian() -> None:
    embedder = HashingEmbedder(dims=8)
    role, data, media_type = embedder.analyze(b"hello world", "text/plain")
    assert role == ROLE and media_type == MEDIA_TYPE
    assert len(data) == 8 * 4
    values = struct.unpack("<8f", data)
    assert math.isclose(math.sqrt(sum(v * v for v in values)), 1.0, rel_tol=1e-6)


def test_embedding_is_deterministic() -> None:
    assert HashingEmbedder().analyze(b"same text", "text/plain") == HashingEmbedder().analyze(
        b"same text", "text/plain"
    )
    assert VERSION == "1"


def test_similar_text_scores_higher() -> None:
    embedder = HashingEmbedder()
    query = embedder.vector("cyberpunk noir city")
    same = embedder.vector("noir city cyberpunk")
    other = embedder.vector("baking bread recipe")

    def cosine(left: tuple[float, ...], right: tuple[float, ...]) -> float:
        return sum(a * b for a, b in zip(left, right, strict=True))

    assert cosine(query, same) > cosine(query, other)


def test_empty_text_is_zero_vector() -> None:
    assert not any(HashingEmbedder().vector("   ...   "))
    try:
        HashingEmbedder().analyze(b"x", "video/mp4")
    except ValueError as error:
        assert "does not accept" in str(error)
    else:  # pragma: no cover
        raise AssertionError("non-text media type must be rejected")
