"""CLI `similar`: похожие объекты через порт близости (6.3)."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from axislar_core.contracts import (
    EMBEDDING_ROLE,
    ArtifactRef,
    Entity,
    EntityId,
    Provenance,
    make_embedding_artifact,
)

from nu.gamma._internal.cli import main
from nu.psi.contracts.alpha import Config
from nu.psi.product import build_product

PROVENANCE = Provenance(plugin="fake-embedder", version="1.0", at=datetime(2026, 1, 1, tzinfo=UTC))


def run(tmp_path: Path, *argv: str) -> int:
    return main(["--store", "json", "--data", str(tmp_path / "vault.json"), *argv])


async def _seed(tmp_path: Path) -> None:
    product = build_product(config=Config(store="json", data=tmp_path / "vault.json"))
    storage = product.core
    for entity_id, values in (("src", (1.0, 0.0)), ("near", (0.6, 0.8)), ("far", (0.0, 1.0))):
        artifact = make_embedding_artifact(values)
        assert await storage.put_artifact(artifact) == []
        reference = ArtifactRef(
            content_hash=artifact.content_hash,
            media_type=artifact.media_type,
            size=artifact.size,
            derived_by=PROVENANCE,
        )
        assert (
            await storage.upsert(
                Entity(id=EntityId(entity_id), kind="note", artifacts={EMBEDDING_ROLE: reference})
            )
            == []
        )


def test_similar_lists_neighbours(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    asyncio.run(_seed(tmp_path))
    capsys.readouterr()

    assert run(tmp_path, "similar", "--id", "src", "--json") == 0
    hits = json.loads(capsys.readouterr().out)
    assert [hit["id"] for hit in hits] == ["near", "far"]
    assert hits[0]["score"] > hits[1]["score"]


def test_similar_human_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    asyncio.run(_seed(tmp_path))
    capsys.readouterr()

    assert run(tmp_path, "similar", "--id", "src", "--k", "1") == 0
    out = capsys.readouterr().out
    assert "# total=1" in out
    assert "near" in out


def test_similar_reports_missing_embedding(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(tmp_path, "put", "--id", "plain", "--kind", "note") == 0
    capsys.readouterr()

    assert run(tmp_path, "similar", "--id", "plain") == 2
    assert "embedding" in capsys.readouterr().err


def _seed_text_note(tmp_path: Path, entity_id: str, text: str) -> None:
    body = tmp_path / f"{entity_id}.txt"
    body.write_text(text, encoding="utf-8")
    assert run(tmp_path, "artifact", "put", str(body), "--media-type", "text/plain") == 0
    return None


def test_similar_by_text_through_hashing_embedder(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for entity_id, text in (("night", "noir city neon"), ("bakery", "bread and butter")):
        capsys.readouterr()
        body = tmp_path / f"{entity_id}.txt"
        body.write_text(text, encoding="utf-8")
        assert run(tmp_path, "artifact", "put", str(body), "--media-type", "text/plain") == 0
        content_hash = capsys.readouterr().out.split()[0]
        assert (
            run(
                tmp_path,
                "put",
                "--id",
                entity_id,
                "--kind",
                "note",
                "--artifact",
                f"body={content_hash}",
            )
            == 0
        )

    assert run(tmp_path, "analyze", "--analyzer", "hashing", "--input-role", "body", "--apply") == 0
    capsys.readouterr()
    assert run(tmp_path, "similar", "--text", "noir city", "--embedder", "hashing", "--json") == 0
    hits = json.loads(capsys.readouterr().out)
    assert hits[0]["id"] == "night"
    assert hits[0]["score"] > (hits[1]["score"] if len(hits) > 1 else 0.0)


def test_similar_text_requires_embedder(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(tmp_path, "similar", "--text", "x", "--embedder", "missing") == 2
    assert "missing" in capsys.readouterr().err
