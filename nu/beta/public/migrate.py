"""Миграция скаляров в оси (ADR-0044, этап B3).

Скаляры в целевой модели отсутствуют: `name`, `description`, `path`,
`filename` — такие же атрибуты, как всё остальное, и живут фасетами типа
`text`. Команда переносит значения и убирает скаляры у объекта, не теряя
данных и не трогая чужие оси.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from axislar_core.contracts import (
    AxisDefinition,
    AxisKind,
    Entity,
    StorageSchema,
    TextValue,
)

#: Как скаляр превращается в ось по умолчанию: имя скаляра → ось.
DEFAULT_MAP: Mapping[str, str] = {
    "title": "name",
    "name": "name",
    "description": "description",
    "path": "path",
    "filename": "filename",
}

#: Оси, которые ищутся по вхождению.
SEARCHABLE = frozenset({"name", "description", "path", "filename"})


@dataclass(frozen=True, slots=True)
class ScalarMove:
    """Один перенос: какой скаляр, в какую ось и с каким значением."""

    entity_id: str
    scalar: str
    axis: str
    value: str


@dataclass(frozen=True, slots=True)
class MigrationPlan:
    """Что будет сделано: оси, объекты, переносы и оставшиеся скаляры."""

    moves: tuple[ScalarMove, ...] = ()
    axes_to_add: tuple[str, ...] = ()
    conflicts: tuple[str, ...] = ()
    kept: Mapping[str, int] = field(default_factory=dict)
    entities: int = 0

    @property
    def axis_names(self) -> tuple[str, ...]:
        return self.axes_to_add

    def summary(self) -> str:
        parts = [f"объектов: {self.entities}", f"переносов: {len(self.moves)}"]
        if self.axes_to_add:
            parts.append("оси: " + ", ".join(self.axes_to_add))
        if self.kept:
            kept = ", ".join(f"{name}={count}" for name, count in sorted(self.kept.items()))
            parts.append(f"осталось скалярами: {kept}")
        if self.conflicts:
            parts.append(f"конфликтов: {len(self.conflicts)}")
        return ", ".join(parts)

    def as_dict(self) -> dict[str, object]:
        return {
            "entities": self.entities,
            "moves": len(self.moves),
            "axes_to_add": list(self.axes_to_add),
            "kept": dict(self.kept),
            "conflicts": list(self.conflicts),
        }


def plan_scalar_migration(
    entities: Iterable[Entity],
    schema: StorageSchema,
    mapping: Mapping[str, str] | None = None,
) -> MigrationPlan:
    """Спланировать перенос скаляров в текстовые оси."""
    table = dict(DEFAULT_MAP if mapping is None else mapping)
    moves: list[ScalarMove] = []
    conflicts: list[str] = []
    kept: Counter[str] = Counter()
    used: set[str] = set()
    count = 0

    for entity in entities:
        count += 1
        for scalar, raw in entity.scalars.items():
            axis = table.get(scalar)
            if axis is None:
                kept[scalar] += 1
                continue
            existing = schema.axis(axis)
            if existing is not None and existing.kind is not AxisKind.TEXT:
                conflicts.append(f"ось {axis!r} уже есть и она {existing.kind.value}, а не text")
                continue
            moves.append(ScalarMove(entity_id=entity.id, scalar=scalar, axis=axis, value=str(raw)))
            used.add(axis)

    axes_to_add = tuple(sorted(name for name in used if schema.axis(name) is None))
    return MigrationPlan(
        moves=tuple(moves),
        axes_to_add=axes_to_add,
        conflicts=tuple(sorted(set(conflicts))),
        kept=dict(kept),
        entities=count,
    )


def apply_scalar_migration(plan: MigrationPlan) -> tuple[AxisDefinition, ...]:
    """Оси, которые нужно завести перед записью объектов."""
    return tuple(
        AxisDefinition(
            name=name,
            kind=AxisKind.TEXT,
            sortable=True,
            searchable=name in SEARCHABLE,
        )
        for name in plan.axes_to_add
    )


def rewrite_entity(entity: Entity, moves: tuple[ScalarMove, ...]) -> Entity:
    """Объект без скаляров: значения переехали в текстовые фасеты."""
    facets = dict(entity.facets)
    for move in moves:
        if move.entity_id != entity.id:
            continue
        facets[move.axis] = (TextValue(value=move.value),)
    return entity.model_copy(update={"facets": facets, "scalars": {}})
