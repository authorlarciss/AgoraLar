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
