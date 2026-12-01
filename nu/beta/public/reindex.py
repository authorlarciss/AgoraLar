"""Обратный разбор внутреннего хранилища (ADR-0035 §7).

Человек правит заметки руками — frontmatter и ссылки. `reindex` читает
`notes/`, сравнивает с моделью и готовит обновления: оси из frontmatter,
ссылки из тела, отчёт о битых ссылках и о заметках, которые модель не знает.
Модель остаётся источником истины по идентичности; файл — по содержимому.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from axislar_core.contracts import (
    AxisDefinition,
    AxisKind,
    CategoricalValue,
    DateValue,
    Entity,
    EntityId,
    FacetValue,
    MeasurableValue,
    ReferenceValue,
    StorageSchema,
    TextValue,
)

#: Разделитель frontmatter.
FENCE = "---"

#: `[[target|alias]]`, `[[target#anchor]]`.
_WIKI_RE = re.compile(r"\[\[([^\]|#]*)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]")


@dataclass(frozen=True, slots=True)
class BrokenLink:
    """Ссылка на объект, которого нет в хранилище."""

    note: str
    target: str


@dataclass(frozen=True, slots=True)
class ReindexPlan:
    """Что изменится после разбора заметок."""

    updates: tuple[Entity, ...] = ()
    unknown: tuple[str, ...] = ()
    broken: tuple[BrokenLink, ...] = ()
    unchanged: int = 0

    def broken_by_note(self) -> dict[str, tuple[str, ...]]:
        """Битые ссылки, сгруппированные по заметке (для отчёта)."""
        grouped: dict[str, list[str]] = {}
        for item in self.broken:
            grouped.setdefault(item.note, []).append(item.target)
        return {note: tuple(targets) for note, targets in sorted(grouped.items())}

    def summary(self) -> str:
        text = f"обновлений: {len(self.updates)}, без изменений: {self.unchanged}"
        if self.unknown:
            text += f", незнакомых заметок: {len(self.unknown)}"
        if self.broken:
            text += f", битых ссылок: {len(self.broken)}"
        return text


@dataclass(frozen=True, slots=True)
class ParsedNote:
    """Разобранная заметка: frontmatter, тело и ссылки."""

    path: str
    front: Mapping[str, str] = field(default_factory=dict)
    body: str = ""
    links: tuple[str, ...] = ()
    #: Исходный текст заметки: переименование правит его целиком.
    text: str = ""


def parse_note(path: str, text: str) -> ParsedNote:
    """Прочитать frontmatter и ссылки; без frontmatter заметка не наша."""
    lines = text.replace("\r\n", "\n").splitlines()
    front: dict[str, str] = {}
    body_start = 0
    if lines and lines[0].strip() == FENCE:
        for index, line in enumerate(lines[1:], start=1):
            if line.strip() == FENCE:
                body_start = index + 1
                break
            key, separator, value = line.partition(":")
            if separator:
                front[key.strip()] = value.strip()
    body = "\n".join(lines[body_start:])
    links = tuple(match.group(1).strip() for match in _WIKI_RE.finditer(body))
    return ParsedNote(path=path, front=front, body=body, links=links, text=text)


def plan_reindex(
    notes: Iterable[ParsedNote],
    entities: Sequence[Entity],
    schema: StorageSchema,
) -> ReindexPlan:
    """Сравнить заметки с моделью: обновления, незнакомое, битые ссылки."""
    known = {str(entity.id): entity for entity in entities}
    names = {str(entity.id): _note_stem(entity) for entity in entities}
    by_name = _names_index(entities, names)
    for note in notes:
        # Алиасы из frontmatter: старая ссылка разрешается до переписывания.
        note_id = note.front.get("id")
        if not note_id:
            continue
        for alias in _split(note.front.get("aliases", "")):
            by_name.setdefault(alias, note_id)

    updates: list[Entity] = []
    unknown: list[str] = []
    broken: list[BrokenLink] = []
    unchanged = 0

    for note in notes:
        raw_id = note.front.get("id")
        if not raw_id or raw_id not in known:
            unknown.append(note.path)
            continue
        entity = known[raw_id]
        facets = _facets_from_note(note, schema, by_name, broken)
        if facets == dict(entity.facets):
            unchanged += 1
            continue
        updates.append(entity.model_copy(update={"facets": facets}))
    return ReindexPlan(
        updates=tuple(updates),
        unknown=tuple(unknown),
        broken=tuple(broken),
        unchanged=unchanged,
    )


def read_notes_with_text(data_dir: Path) -> tuple[ParsedNote, ...]:
    """Прочитать все заметки хранилища (для CLI reindex)."""
    root = Path(data_dir) / "notes"
    if not root.is_dir():
        return ()
    notes: list[ParsedNote] = []
    for path in sorted(root.rglob("*.md")):
        relative = path.relative_to(root).as_posix()
        notes.append(parse_note(relative, path.read_text(encoding="utf-8")))
    return tuple(notes)


def _facets_from_note(
    note: ParsedNote,
    schema: StorageSchema,
    by_name: Mapping[str, str],
    broken: list[BrokenLink],
) -> dict[str, tuple[FacetValue, ...]]:
    facets: dict[str, tuple[FacetValue, ...]] = {}
    for key, raw in note.front.items():
        if key in {"id", "kind"}:
            continue
        axis = schema.axis(key)
        if axis is None:
            continue
        values = _split(raw)
        if not values:
            continue
        facets[key] = tuple(
            value for value in (_facet(axis, item) for item in values) if value is not None
        )
    for target in note.links:
        axis = _reference_axis(schema)
        if axis is None:
            break
        entity_id = by_name.get(target)
        if entity_id is None:
            broken.append(BrokenLink(note=note.path, target=target))
            continue
        facets.setdefault(axis.name, ())
        facets[axis.name] = (*facets[axis.name], ReferenceValue(target=EntityId(entity_id)))
    return facets


def _reference_axis(schema: StorageSchema) -> AxisDefinition | None:
    for axis in schema.axes:
        if axis.kind is AxisKind.REFERENCE:
            return axis
    return None


def _facet(axis: AxisDefinition, raw: str) -> FacetValue | None:
    text = raw.strip()
    if not text:
        return None
    if axis.kind is AxisKind.DATE:
        try:
            moment = datetime.fromisoformat(text).replace(tzinfo=UTC)
        except ValueError:
            return None
        return DateValue(value=moment.timestamp())
    if axis.kind is AxisKind.MEASURABLE:
        try:
            return MeasurableValue(value=float(text))
        except ValueError:
            return None
    if axis.kind is AxisKind.TEXT:
        return TextValue(value=text)
    return CategoricalValue(value=text)


def _split(raw: str) -> list[str]:
    value = raw.strip()
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
        return [item.strip() for item in value.split(",") if item.strip()]
    return [value] if value else []


def _names_index(entities: Sequence[Entity], names: Mapping[str, str]) -> dict[str, str]:
    """Разрешение ссылок: полное имя заметки, отображаемое имя и алиасы."""
    index: dict[str, str] = {}
    for entity in entities:
        entity_id = str(entity.id)
        index[names[entity_id]] = entity_id
        display = _display(entity)
        if display:
            index.setdefault(display, entity_id)
        for alias in _aliases_of(entity):
            index.setdefault(alias, entity_id)
    return index


def _aliases_of(entity: Entity) -> tuple[str, ...]:
    values: list[str] = []
    for value in entity.facets.get("aliases", ()):
        raw = getattr(value, "value", None)
        if isinstance(raw, str) and raw:
            values.append(raw)
    for scalar in ("aliases",):
        raw = entity.scalars.get(scalar)
        if isinstance(raw, str) and raw:
            values.extend(item.strip() for item in raw.split(",") if item.strip())
    return tuple(values)


def _display(entity: Entity) -> str:
    from nu.beta.public.internal import _display as display  # noqa: PLC0415

    return display(entity)


def _note_stem(entity: Entity) -> str:
    from nu.beta.public.internal import note_name

    return note_name(entity).removesuffix(".md")
