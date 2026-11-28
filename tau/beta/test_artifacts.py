"""Артефакты: GC по достижимости и запрос по роли (6.2)."""

from __future__ import annotations

from datetime import UTC, datetime

from axislar_core.contracts import (
    Artifact,
    ArtifactRef,
    Entity,
    EntityId,
    IStorageEngine,
    build_core,
    make_artifact,
)

from nu.psi.contracts.beta import (
    apply_artifact_gc,
    objects_with_artifact,
    plan_artifact_gc,
    referenced_hashes,
)


def ref(artifact: Artifact) -> ArtifactRef:
    return ArtifactRef(
        content_hash=artifact.content_hash,
        media_type=artifact.media_type,
        size=artifact.size,
    )


async def engine_with_artifacts() -> tuple[IStorageEngine, Artifact, Artifact]:
    engine = build_core().storage
    used = make_artifact(b"used bytes", "video/mp4")
    orphan = make_artifact(b"nobody uses me", "image/png")
    assert await engine.put_artifact(used) == []
    assert await engine.put_artifact(orphan) == []
    entity = Entity(
        id=EntityId("v-1"),
        kind="video",
        artifacts={"media": ref(used)},
    )
    assert await engine.upsert(entity) == []
    return engine, used, orphan


async def test_plan_finds_only_unreachable() -> None:
    engine, used, orphan = await engine_with_artifacts()
    plan = await plan_artifact_gc(engine)
    assert plan.unreachable == (orphan.content_hash,)
    assert plan.freed_bytes == len(b"nobody uses me")
    assert plan.reachable == 1
    assert plan.total_to_delete == 1


async def test_tombstone_keeps_artifacts_reachable() -> None:
    engine, used, _ = await engine_with_artifacts()
    stored = await engine.get(EntityId("v-1"))
    assert stored is not None
    tombstone = stored.model_copy(update={"deleted_at": datetime.now(UTC)})
    assert await engine.upsert(tombstone) == []

    plan = await plan_artifact_gc(engine)
    assert used.content_hash not in plan.unreachable, "tombstone ещё может воскреснуть"


async def test_apply_removes_only_orphans() -> None:
    engine, used, orphan = await engine_with_artifacts()
    plan, removed = await apply_artifact_gc(engine)
    assert removed == (orphan.content_hash,)
    assert await engine.get_artifact(orphan.content_hash) is None
    assert await engine.get_artifact(used.content_hash) is not None
    assert (await plan_artifact_gc(engine)).unreachable == ()


async def test_objects_with_artifact_role() -> None:
    engine, used, _ = await engine_with_artifacts()
    rows = await objects_with_artifact(engine, role="media")
    assert [(str(entity_id), role) for entity_id, role, _ in rows] == [("v-1", "media")]
    assert await objects_with_artifact(engine, role="preview") == ()
    assert len(await objects_with_artifact(engine)) == 1


def test_referenced_hashes_deduplicates() -> None:
    artifact = make_artifact(b"x", "video/mp4")
    first = Entity(id=EntityId("a"), kind="video", artifacts={"media": ref(artifact)})
    second = Entity(id=EntityId("b"), kind="video", artifacts={"copy": ref(artifact)})
    assert referenced_hashes([first, second]) == {artifact.content_hash}
