"""Экспорт модели в линейное дерево (ADR-0035 §6, ADR-0041, ADR-0044).

Многомерная модель — источник истины; линейное дерево — проекция для внешнего
потребителя (лоадер навыков, чужой тулинг). Проекция не должна молчать:
объект с несколькими родителями попадает в отчёт, а не в случайную папку.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from axislar_core.contracts import Entity

#: Куда попадают объекты, у которых нет значения по оси.
NONE_BUCKET = "_none"

#: Политика для мультизначных осей: первое значение, все, или отказ.
MULTI_POLICIES = ("first", "all", "error")

_SLUG_RE = re.compile(r"[^\w.\-]+", re.UNICODE)


@dataclass(frozen=True, slots=True)
class TreeEntry:
    """Один файл проекции: путь и объект, который туда попадает."""

    path: str
    entity_id: str


@dataclass(frozen=True, slots=True)
class Ambiguity:
    """Объект с несколькими значениями по оси: выбор родителя неоднозначен."""

    entity_id: str
    axis: str
    values: tuple[str, ...]
    chosen: str | None


@dataclass(frozen=True, slots=True)
class TreePlan:
    """Что будет записано: без записи, только план и отчёт."""

    entries: tuple[TreeEntry, ...] = ()
    ambiguous: tuple[Ambiguity, ...] = ()
    skipped: tuple[str, ...] = ()
    files: Mapping[str, str] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "entries": [{"path": entry.path, "entity": entry.entity_id} for entry in self.entries],
            "ambiguous": [
                {
                    "entity": item.entity_id,
                    "axis": item.axis,
                    "values": list(item.values),
                    "chosen": item.chosen,
                }
                for item in self.ambiguous
            ],
            "skipped": list(self.skipped),
            "files": len(self.files),
        }

    def summary(self) -> str:
        text = f"файлов: {len(self.entries)}, объектов: {len(self.files)}"
        if self.ambiguous:
            text += f", неоднозначных: {len(self.ambiguous)}"
        if self.skipped:
            text += f", пропущено: {len(self.skipped)}"
        return text


def slugify(value: str, *, limit: int = 60) -> str:
    """Имя для файловой системы: безопасный slug без потери читаемости."""
    cleaned = _SLUG_RE.sub("-", value).strip("-.")
    return (cleaned[:limit] or "object").strip("-.") or "object"


def plan_tree_export(
    entities: Iterable[Entity],
    axes: Sequence[str],
    *,
    multi: str = "first",
    suffix: str = ".json",
) -> TreePlan:
    """Спланировать проекцию по осям: путь = значения осей + имя объекта.

    `multi` — что делать, если у объекта несколько значений по оси:
    `first` (взять первое и отметить неоднозначность), `all` (записать в
    каждую папку) или `error` (пропустить и отметить).
    """
    if multi not in MULTI_POLICIES:
        raise ValueError(f"multi={multi!r}; допустимо: {', '.join(MULTI_POLICIES)}")
    entries: list[TreeEntry] = []
    ambiguous: list[Ambiguity] = []
    skipped: list[str] = []
    payloads: dict[str, str] = {}
    taken: set[str] = set()

    for entity in entities:
        branches: list[list[str]] = [[]]
        aborted = False
        for axis in axes:
            values = _axis_values(entity, axis)
            if not values:
                for branch in branches:
                    branch.append(NONE_BUCKET)
                continue
            if len(values) == 1:
                for branch in branches:
                    branch.append(values[0])
                continue
            chosen = values[0] if multi != "error" else None
            ambiguous.append(
                Ambiguity(entity_id=entity.id, axis=axis, values=tuple(values), chosen=chosen)
            )
            if multi == "error":
                aborted = True
                break
            if multi == "first":
                for branch in branches:
                    branch.append(values[0])
                continue
            branches = [branch + [value] for branch in branches for value in values]
        if aborted:
            skipped.append(entity.id)
            continue
        if not branches:
            skipped.append(entity.id)
            continue

        name = _display_name(entity)
        stem = f"{slugify(name)}--{entity.id[:8]}"
        payload = _payload(entity)
        payloads[entity.id] = payload
        for branch in branches:
            path = str(PurePosixPath(*branch, f"{stem}{suffix}")) if branch else f"{stem}{suffix}"
            candidate = path
            index = 1
            while candidate in taken:
                index += 1
                candidate = str(PurePosixPath(path).with_name(f"{stem}-{index}{suffix}"))
            taken.add(candidate)
            entries.append(TreeEntry(path=candidate, entity_id=entity.id))

    return TreePlan(
        entries=tuple(entries),
        ambiguous=tuple(ambiguous),
        skipped=tuple(skipped),
        files=payloads,
    )


def render_tree(plan: TreePlan, root: object) -> list[object]:
    """Записать план на диск: каталоги создаются, файлы — из `files`."""
    from pathlib import Path

    base = Path(str(root))
    written: list[Path] = []
    for entry in plan.entries:
        target = base / entry.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(plan.files[entry.entity_id], encoding="utf-8")
        written.append(target)
    return list(written)


def _axis_values(entity: Entity, axis: str) -> list[str]:
    values: list[str] = []
    for value in entity.facets.get(axis, ()):
        raw = getattr(value, "value", None)
        if raw is None:
            raw = getattr(value, "target", None)
        if raw is not None:
            values.append(str(raw))
    return values


def _display_name(entity: Entity) -> str:
    for scalar in ("name", "title", "filename"):
        value = entity.scalars.get(scalar)
        if isinstance(value, str) and value.strip():
            return value
    return entity.id[:8]


def _payload(entity: Entity) -> str:
    data = {
        "id": entity.id,
        "kind": entity.kind,
        "scalars": dict(entity.scalars),
        "facets": {
            axis: [
                getattr(value, "value", None) or getattr(value, "target", None) for value in values
            ]
            for axis, values in entity.facets.items()
        },
        "rev": entity.rev,
    }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"
