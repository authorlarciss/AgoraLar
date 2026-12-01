"""Обратный разбор заметок: обновления, незнакомое, битые ссылки (ADR-0035 §7)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from axislar_core.contracts import (
    AxisDefinition,
    AxisKind,
    CategoricalValue,
    DateValue,
    Entity,
    EntityId,
    ReferenceValue,
    StorageSchema,
    TextValue,
)

from nu.beta.public.reindex import parse_note, plan_reindex, read_notes_with_text

SCHEMA = StorageSchema(
    axes=(
        AxisDefinition(name="name", kind=AxisKind.TEXT, sortable=True),
        AxisDefinition(name="tags", kind=AxisKind.CATEGORICAL, multi=True),
        AxisDefinition(name="created", kind=AxisKind.DATE),
        AxisDefinition(name="related", kind=AxisKind.REFERENCE, multi=True),
    )
)


def entity(note_id: str, name: str) -> Entity:
    return Entity(
        id=EntityId(note_id),
        kind="note",
        facets={"name": (TextValue(value=name),), "tags": (CategoricalValue(value="old"),)},
    )


NOTE = """---
id: 11111111-2222-3333-4444-555555555555
kind: note
name: Новое имя
tags: [noir, city]
created: 2025-01-29
---

# Заголовок

Ссылки: [[Другая--99999999]].
"""


def test_parse_note_reads_frontmatter_and_links() -> None:
    parsed = parse_note("a.md", NOTE)
    assert parsed.front["name"] == "Новое имя"
    assert parsed.front["tags"] == "[noir, city]"
    assert parsed.links == ("Другая--99999999",)


def test_reindex_updates_changed_facets() -> None:
    existing = entity("11111111-2222-3333-4444-555555555555", "Старое имя")
    plan = plan_reindex([parse_note("a.md", NOTE)], [existing], SCHEMA)
    assert len(plan.updates) == 1
    facets = plan.updates[0].facets
    assert isinstance(facets["name"][0], TextValue) and facets["name"][0].value == "Новое имя"
    tags = tuple(value for value in facets["tags"] if isinstance(value, CategoricalValue))
    assert [value.value for value in tags] == ["noir", "city"]
    created = facets["created"][0]
    assert isinstance(created, DateValue)
    assert created.value == datetime(2025, 1, 29, tzinfo=UTC).timestamp()


def test_unchanged_note_is_counted() -> None:
    existing = Entity(
        id=EntityId("11111111-2222-3333-4444-555555555555"),
        kind="note",
        facets={
            "name": (TextValue(value="Новое имя"),),
            "tags": (CategoricalValue(value="noir"), CategoricalValue(value="city")),
            "created": (DateValue(value=datetime(2025, 1, 29, tzinfo=UTC).timestamp()),),
        },
    )
    plan = plan_reindex([parse_note("a.md", NOTE)], [existing], SCHEMA)
    assert plan.updates == ()
    assert plan.unchanged == 1


def test_unknown_note_is_reported() -> None:
    plan = plan_reindex([parse_note("a.md", NOTE)], [], SCHEMA)
    assert plan.unknown == ("a.md",)


def test_link_resolves_to_reference() -> None:
    target = entity("99999999-2222-3333-4444-555555555555", "Другая")
    source = entity("11111111-2222-3333-4444-555555555555", "Старое")
    plan = plan_reindex([parse_note("a.md", NOTE)], [source, target], SCHEMA)
    refs = plan.updates[0].facets["related"]
    assert isinstance(refs[0], ReferenceValue)
    assert refs[0].target == "99999999-2222-3333-4444-555555555555"


def test_broken_link_is_reported() -> None:
    source = entity("11111111-2222-3333-4444-555555555555", "Старое")
    plan = plan_reindex([parse_note("a.md", NOTE)], [source], SCHEMA)
    assert plan.broken and plan.broken[0].target == "Другая--99999999"
    assert "битых ссылок" in plan.summary()


def test_read_notes_walks_directory(tmp_path: Path) -> None:
    (tmp_path / "notes" / "sub").mkdir(parents=True)
    (tmp_path / "notes" / "sub" / "a.md").write_text(NOTE, encoding="utf-8")
    notes = read_notes_with_text(tmp_path)
    assert len(notes) == 1


def test_broken_links_helper_exists() -> None:
    from nu.beta.public.reindex import BrokenLink

    assert BrokenLink(note="a.md", target="x").target == "x"


def test_alias_resolves_link() -> None:
    """Старое имя после переименования разрешается через алиас (ADR-0036 §5)."""
    from axislar_core.contracts import CategoricalValue

    target = entity("99999999-2222-3333-4444-555555555555", "Новое имя")
    target = target.model_copy(
        update={"facets": {**target.facets, "aliases": (CategoricalValue(value="Старое имя"),)}}
    )
    source = entity("11111111-2222-3333-4444-555555555555", "Источник")
    text = """---
id: 11111111-2222-3333-4444-555555555555
---
Ссылка: [[Старое имя]].
"""
    plan = plan_reindex([parse_note("a.md", text)], [source, target], SCHEMA)
    refs = plan.updates[0].facets["related"]
    assert isinstance(refs[0], ReferenceValue)
    assert refs[0].target == "99999999-2222-3333-4444-555555555555"
    assert plan.broken == ()


def test_frontmatter_aliases_resolve_links() -> None:
    """Алиасы из frontmatter заметки разрешают старые ссылки (ADR-0036 §5)."""
    target_text = """---
id: 99999999-2222-3333-4444-555555555555
name: Новое имя
aliases: [Старое, Совсем старое]
---
"""
    source_text = """---
id: 11111111-2222-3333-4444-555555555555
---
[[Совсем старое]]
"""
    source = entity("11111111-2222-3333-4444-555555555555", "Источник")
    target = entity("99999999-2222-3333-4444-555555555555", "Новое имя")
    plan = plan_reindex(
        [parse_note("a.md", source_text), parse_note("b.md", target_text)],
        [source, target],
        SCHEMA,
    )
    refs = [entity for entity in plan.updates if str(entity.id).startswith("1111")]
    assert refs, "источник обновился"
    related = refs[0].facets["related"]
    assert isinstance(related[0], ReferenceValue)
    assert plan.broken == ()


def test_broken_links_are_grouped_by_note() -> None:
    text = """---
id: 11111111-2222-3333-4444-555555555555
---
[[Нет--один]] и [[Нет--два]]
"""
    source = entity("11111111-2222-3333-4444-555555555555", "Источник")
    plan = plan_reindex([parse_note("a.md", text)], [source], SCHEMA)
    grouped = plan.broken_by_note()
    assert grouped == {"a.md": ("Нет--один", "Нет--два")}
