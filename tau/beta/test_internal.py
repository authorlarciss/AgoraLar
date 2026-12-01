"""Внутреннее хранилище: заметки, зеркала, перечень (ADR-0035)."""

from __future__ import annotations

from pathlib import Path

from axislar_core.contracts import (
    CategoricalValue,
    DateValue,
    Entity,
    EntityId,
    MeasurableValue,
    ReferenceValue,
    TextValue,
)

from nu.beta.public.internal import (
    apply_materialize,
    note_name,
    plan_materialize,
    read_notes,
)

NOTE = Entity(
    id=EntityId("11111111-2222-3333-4444-555555555555"),
    kind="note",
    facets={
        "name": (TextValue(value="Berserk: разбор"),),
        "tags": (CategoricalValue(value="noir"), CategoricalValue(value="city")),
        "created": (DateValue(value=1735689600.0),),
        "duration": (MeasurableValue(value=122.5, unit="s"),),
        "related": (ReferenceValue(target=EntityId("99999999-2222-3333-4444-555555555555")),),
        "path": (TextValue(value="a/b.md"),),
    },
)


def test_note_name_is_slug_and_short_id() -> None:
    assert note_name(NOTE) == "Berserk-разбор--11111111.md", "кириллица сохраняется"


def test_frontmatter_has_axes_dates_and_links() -> None:
    plan = plan_materialize([NOTE])
    text = plan.notes[0].text
    assert "id: 11111111-2222-3333-4444-555555555555" in text
    assert "name: Berserk: разбор" in text
    assert "tags: [noir, city]" in text
    assert "created: 2025-01-01" in text, "дата — календарём"
    assert "duration: 122.5" in text
    assert "path" not in text.split("---")[1], "технические оси в frontmatter не пишутся"
    assert "[[99999999]]" in text, "ссылка на неизвестный объект — короткий id"


def test_views_create_mirror_links() -> None:
    plan = plan_materialize([NOTE], views={"by-tag": ["tags"]})
    links = plan.views["by-tag"]
    assert len(links) == 1
    assert links[0].link == "noir/Berserk-разбор--11111111.md"


def test_apply_writes_notes_and_symlinks(tmp_path: Path) -> None:
    plan = plan_materialize([NOTE], views={"by-tag": ["tags"]})
    created = apply_materialize(plan, tmp_path)
    assert len(created) == 1
    note = tmp_path / "notes" / plan.notes[0].path
    assert note.is_file()
    link = tmp_path / "views" / "by-tag" / "noir" / note.name
    assert link.is_symlink()
    assert link.resolve() == note.resolve()


def test_apply_is_idempotent(tmp_path: Path) -> None:
    plan = plan_materialize([NOTE], views={"by-tag": ["tags"]})
    apply_materialize(plan, tmp_path)
    apply_materialize(plan, tmp_path)
    assert read_notes(tmp_path) == (plan.notes[0].path,)


def test_missing_axis_goes_to_none_bucket() -> None:
    plan = plan_materialize([NOTE], views={"by-zone": ["zone"]})
    assert plan.views["by-zone"][0].link.startswith("_none/")


def test_deleted_entities_are_skipped() -> None:
    from datetime import UTC, datetime

    deleted = NOTE.model_copy(update={"deleted_at": datetime.now(UTC)})
    plan = plan_materialize([deleted])
    assert plan.notes == ()


def test_summary_counts() -> None:
    plan = plan_materialize([NOTE], views={"by-tag": ["tags"]})
    assert "заметок: 1" in plan.summary()
    assert "зеркал by-tag: 1" in plan.summary()


def test_plan_blobs_dedups_by_hash() -> None:
    from axislar_core.contracts import ArtifactRef

    from nu.beta.public.internal import plan_blobs

    ref = ArtifactRef(content_hash="a" * 64, media_type="video/mp4", size=10)
    first = NOTE.model_copy(update={"artifacts": {"media": ref}})
    second = NOTE.model_copy(
        update={
            "id": EntityId("22222222-2222-3333-4444-555555555555"),
            "artifacts": {"media": ref},
        }
    )
    blobs = plan_blobs([first, second])
    assert len(blobs) == 1, "один файл на хэш"
    assert blobs[0].path == "aa/" + "a" * 64 + ".mp4"
    assert blobs[0].media_type == "video/mp4"


async def test_apply_blobs_streams_bytes(tmp_path: Path) -> None:
    from io import BytesIO

    from nu.beta.public.internal import BlobFile, apply_blobs

    class Engine:
        async def open_artifact(self, content_hash: str) -> BytesIO:
            return BytesIO(b"payload")

    blobs = (BlobFile(path="bb/x.bin", content_hash="b" * 64, media_type="application/x", size=7),)
    written = await apply_blobs(blobs, Engine(), tmp_path)
    assert len(written) == 1
    assert written[0].read_bytes() == b"payload"
    assert await apply_blobs(blobs, Engine(), tmp_path) == (), "повтор не перезаписывает"


def test_blob_suffix_falls_back_to_subtype() -> None:
    from axislar_core.contracts import ArtifactRef

    from nu.beta.public.internal import _suffix_for, plan_blobs

    assert _suffix_for("image/webp") == ".webp"
    assert _suffix_for("application/octet-stream") == ".octet-stream"
    assert _suffix_for("weird/;bad") == ""
    ref = ArtifactRef(content_hash="d" * 64, media_type="weird/;bad", size=1)
    entity = NOTE.model_copy(update={"artifacts": {"media": ref}})
    assert plan_blobs([entity])[0].path.endswith("d" * 64)


async def test_apply_blobs_skips_missing_bytes(tmp_path: Path) -> None:
    from nu.beta.public.internal import BlobFile, apply_blobs

    class Engine:
        async def open_artifact(self, content_hash: str) -> None:
            return None

    blobs = (BlobFile(path="x/y.bin", content_hash="e" * 64, media_type="x/y", size=0),)
    assert await apply_blobs(blobs, Engine(), tmp_path) == ()


async def test_apply_blobs_writes_sidecar(tmp_path: Path) -> None:
    """Рядом с blob лежат метаданные: хранилище переносимо без модели."""
    import json
    from io import BytesIO

    from nu.beta.public.internal import BlobFile, apply_blobs

    class Engine:
        async def open_artifact(self, content_hash: str) -> BytesIO:
            return BytesIO(b"data")

    blobs = (BlobFile(path="aa/x.mp4", content_hash="a" * 64, media_type="video/mp4", size=4),)
    written = await apply_blobs(blobs, Engine(), tmp_path)
    sidecar = written[0].with_suffix(".json")
    assert sidecar.is_file()
    data = json.loads(sidecar.read_text(encoding="utf-8"))
    assert data["content_hash"] == "a" * 64
    assert data["media_type"] == "video/mp4"
    assert data["size"] == 4
