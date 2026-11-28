"""Артефакты продукта: сборка мусора и запросы по роли (6.2, часть 1).

Байты адресуются хэшем и делятся между объектами, поэтому «удалить артефакт»
нельзя решать по одному объекту: он может быть нужен другому, а после отката
(tombstone → восстановление) — снова нужен и этому. Считаем достижимость от
**всех** объектов, включая tombstone: удаление лишних байтов дешевле, чем
потеря ссылки.

Потоковая отдача (`open_artifact` без загрузки 4 ГБ в память) — решение уровня
ядра и отдельный контракт; здесь только то, что делается существующим API.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from axislar_core.contracts import ArtifactRef, Entity, EntityId, IStorageEngine


@dataclass(frozen=True, slots=True)
class GcPlan:
    """Что можно удалить и сколько это даст."""

    unreachable: tuple[str, ...]
    reachable: int
    freed_bytes: int

    @property
    def total_to_delete(self) -> int:
        return len(self.unreachable)


def referenced_hashes(entities: Iterable[Entity]) -> set[str]:
    """Хэши, на которые ссылается хотя бы один объект (включая tombstone)."""
    hashes: set[str] = set()
    for entity in entities:
        for reference in entity.artifacts.values():
            hashes.add(reference.content_hash)
    return hashes


async def plan_artifact_gc(storage: IStorageEngine) -> GcPlan:
    """План сборки: недостижимые артефакты и освобождаемый объём."""
    stored: Mapping[str, ArtifactRef] = {
        item.content_hash: item for item in await storage.list_artifacts()
    }
    entities = await storage.list_entities(include_deleted=True)
    alive = referenced_hashes(entities)
    unreachable = tuple(sorted(set(stored) - alive))
    freed = sum(stored[item].size for item in unreachable)
    return GcPlan(unreachable=unreachable, reachable=len(alive), freed_bytes=freed)


async def apply_artifact_gc(storage: IStorageEngine) -> tuple[GcPlan, tuple[str, ...]]:
    """Удалить недостижимые артефакты; вернуть план и реально удалённые."""
    plan = await plan_artifact_gc(storage)
    removed: list[str] = []
    for content_hash in plan.unreachable:
        errors = await storage.delete_artifact(content_hash)
        if not errors:
            removed.append(content_hash)
    return plan, tuple(removed)


async def objects_with_artifact(
    storage: IStorageEngine,
    role: str | None = None,
) -> tuple[tuple[EntityId, str, ArtifactRef], ...]:
    """Кто ссылается на артефакты: `(объект, роль, ссылка)`.

    `role=None` — все роли. Используется запросом «объекты с артефактом роли X»
    и превью в UI.
    """
    found: list[tuple[EntityId, str, ArtifactRef]] = []
    for entity in await storage.list_entities():
        for name, reference in sorted(entity.artifacts.items()):
            if role is None or name == role:
                found.append((entity.id, name, reference))
    return tuple(found)


__all__ = [
    "GcPlan",
    "apply_artifact_gc",
    "objects_with_artifact",
    "plan_artifact_gc",
    "referenced_hashes",
]
