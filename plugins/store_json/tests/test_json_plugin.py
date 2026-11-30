"""Плагин JSON: контракт ядра, долговечность, манифест."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from axislar_core.contracts import (
    AxisDefinition,
    AxisKind,
    Capability,
    Entity,
    EntityId,
    IReferenceIndex,
    ReferenceLink,
    ReferenceValue,
    run_reference_index_contract,
    run_similarity_index_contract,
    run_storage_contract,
)

from agora_store_json import JsonStore, JsonStoreError, create, plugin


def store(tmp_path: Path) -> JsonStore:
    return JsonStore(tmp_path / "vault.json")


async def test_passes_kernel_contract(tmp_path: Path) -> None:
    await run_storage_contract(lambda schema: JsonStore(tmp_path / "v.json", schema))


async def test_passes_similarity_contract(tmp_path: Path) -> None:
    await run_similarity_index_contract(lambda schema: JsonStore(tmp_path / "v.json", schema))


async def test_data_survives_reopen(tmp_path: Path) -> None:
    engine = store(tmp_path)
    await engine.add_axis(AxisDefinition(name="theme", kind=AxisKind.CATEGORICAL))
    await engine.upsert(
        Entity.model_validate(
            {
                "id": "e-1",
                "kind": "edit",
                "facets": {"theme": [{"kind": "categorical", "value": "noir"}]},
            }
        )
    )

    reopened = store(tmp_path)
    assert await reopened.count() == 1
    assert (await reopened.get(EntityId("e-1"))) is not None


async def test_broken_json_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "vault.json"
    path.write_text("{broken", encoding="utf-8")
    with pytest.raises(JsonStoreError, match="broken JSON"):
        await JsonStore(path).count()


async def test_unsupported_version_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "vault.json"
    path.write_text(json.dumps({"version": 99, "schema": {}, "entities": []}), encoding="utf-8")
    with pytest.raises(JsonStoreError, match="unsupported store version"):
        await JsonStore(path).count()


def test_manifest_is_plain_data() -> None:
    manifest = plugin()
    assert manifest["requires_contract"] == ">=8,<9"
    assert callable(manifest["factory"])


def test_create_uses_options_path(tmp_path: Path) -> None:
    engine = create({"path": str(tmp_path / "custom.json")})
    assert isinstance(engine, JsonStore)


async def test_artifacts_survive_reopen(tmp_path: Path) -> None:
    from axislar_core.contracts import ArtifactRef, make_artifact

    path = tmp_path / "vault.json"
    artifact = make_artifact(b"preview-bytes", "image/png")
    engine = JsonStore(path)
    assert await engine.put_artifact(artifact) == []

    entity = Entity(
        id=EntityId("e-1"),
        kind="edit",
        artifacts={
            "preview": ArtifactRef(
                content_hash=artifact.content_hash,
                media_type=artifact.media_type,
                size=artifact.size,
            )
        },
    )
    assert await engine.upsert(entity) == []

    reopened = JsonStore(path)
    assert await reopened.get_artifact(artifact.content_hash) == artifact
    fetched = await reopened.get(EntityId("e-1"))
    assert fetched is not None and fetched.artifacts == entity.artifacts


async def test_artifact_deletion_is_persisted(tmp_path: Path) -> None:
    from axislar_core.contracts import make_artifact

    path = tmp_path / "vault.json"
    artifact = make_artifact(b"temp", "text/plain")
    engine = JsonStore(path)
    await engine.put_artifact(artifact)
    assert await engine.delete_artifact(artifact.content_hash) == []

    assert await JsonStore(path).get_artifact(artifact.content_hash) is None


async def test_binary_artifact_survives_reopen(tmp_path: Path) -> None:
    """Регрессия: бинарные байты не обязаны быть UTF-8 (ядро 0.9.1)."""
    from axislar_core.contracts import make_artifact

    path = tmp_path / "vault.json"
    artifact = make_artifact(bytes(range(256)), "application/octet-stream")
    engine = JsonStore(path)
    assert await engine.put_artifact(artifact) == []

    assert await JsonStore(path).get_artifact(artifact.content_hash) == artifact


async def test_version_one_with_artifacts_is_rejected(tmp_path: Path) -> None:
    from agora_store_json import JsonStoreError

    path = tmp_path / "vault.json"
    payload = {
        "version": 1,
        "schema": {"axes": [], "scalars": []},
        "artifacts": [{"content_hash": "a" * 64, "media_type": "image/png", "data": "not-base64"}],
        "entities": [],
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(JsonStoreError, match="version 1 with artifacts"):
        await JsonStore(path).count()


async def test_reference_traversal_survives_reopen(tmp_path: Path) -> None:
    """Обратный индекс ядра виден через стор и живёт после переоткрытия."""
    engine = store(tmp_path)
    await engine.add_axis(
        AxisDefinition(name="links", kind=AxisKind.REFERENCE, multi=True, target="note")
    )
    await engine.bulk_upsert(
        [
            Entity(
                id=EntityId("a"),
                kind="note",
                facets={"links": (ReferenceValue(target=EntityId("b")),)},
            ),
            Entity(id=EntityId("b"), kind="note"),
        ]
    )

    assert isinstance(engine, IReferenceIndex)
    assert Capability.TRAVERSE_REFERENCES in engine.capabilities()
    expected = (ReferenceLink(axis="links", entity_id=EntityId("a")),)
    assert await engine.references_to(EntityId("b")) == expected

    reopened = store(tmp_path)
    assert await reopened.references_to(EntityId("b")) == expected


async def test_passes_reference_contract(tmp_path: Path) -> None:
    """Семантика обхода ссылок проверяется контрактным набором ядра (ADR-0021)."""
    await run_reference_index_contract(lambda schema: JsonStore(tmp_path / "ref.db", schema))
