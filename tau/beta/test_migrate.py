"""Миграция скаляров в текстовые оси (ADR-0044, B3)."""

from __future__ import annotations

from axislar_core.contracts import (
    AxisDefinition,
    AxisKind,
    Entity,
    EntityId,
    StorageSchema,
    TextValue,
)

from nu.beta.public.migrate import (
    apply_scalar_migration,
    plan_scalar_migration,
    rewrite_entity,
)


def entity(**scalars: str) -> Entity:
    return Entity(id=EntityId("e-1"), kind="video", scalars=dict(scalars))


def test_plan_maps_known_scalars_to_axes() -> None:
    plan = plan_scalar_migration(
        [entity(title="Berserk", filename="clip.mp4", path="a/b.mp4")], StorageSchema()
    )
    assert plan.axes_to_add == ("filename", "name", "path")
    assert len(plan.moves) == 3
    assert plan.kept == {}


def test_unknown_scalar_stays() -> None:
    plan = plan_scalar_migration([entity(custom="x")], StorageSchema())
    assert plan.moves == ()
    assert plan.kept == {"custom": 1}


def test_custom_mapping() -> None:
    plan = plan_scalar_migration([entity(title="T")], StorageSchema(), {"title": "heading"})
    assert plan.moves[0].axis == "heading"
    assert plan.axes_to_add == ("heading",)


def test_conflict_when_axis_is_not_text() -> None:
    schema = StorageSchema(axes=(AxisDefinition(name="name", kind=AxisKind.CATEGORICAL),))
    plan = plan_scalar_migration([entity(title="Berserk")], schema)
    assert plan.conflicts and "не text" in plan.conflicts[0]


def test_existing_text_axis_is_reused() -> None:
    schema = StorageSchema(axes=(AxisDefinition(name="name", kind=AxisKind.TEXT),))
    plan = plan_scalar_migration([entity(title="Berserk")], schema)
    assert plan.axes_to_add == ()
    assert plan.moves[0].axis == "name"


def test_axes_are_text_sortable_and_searchable() -> None:
    plan = plan_scalar_migration([entity(title="T")], StorageSchema())
    (axis,) = apply_scalar_migration(plan)
    assert axis.kind is AxisKind.TEXT
    assert axis.sortable is True
    assert axis.searchable is True


def test_rewrite_entity_moves_values_and_drops_scalars() -> None:
    original = entity(title="Berserk", filename="clip.mp4")
    plan = plan_scalar_migration([original], StorageSchema())
    updated = rewrite_entity(original, plan.moves)
    assert updated.scalars == {}
    value = updated.facets["name"][0]
    assert isinstance(value, TextValue) and value.value == "Berserk"
    assert isinstance(updated.facets["filename"][0], TextValue)


def test_summary_and_dict() -> None:
    plan = plan_scalar_migration([entity(title="T", custom="x")], StorageSchema())
    assert "переносов: 1" in plan.summary()
    data = plan.as_dict()
    assert data["axes_to_add"] == ["name"]
    assert data["kept"] == {"custom": 1}


def test_conflict_blocks_axes() -> None:
    schema = StorageSchema(axes=(AxisDefinition(name="name", kind=AxisKind.CATEGORICAL),))
    plan = plan_scalar_migration([entity(title="T")], schema)
    assert apply_scalar_migration(plan) == ()
