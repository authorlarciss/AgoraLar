"""Переименование объекта: имя, файл и все ссылки разом (ADR-0036 §3–5).

Ссылка в модели — идентификатор, имя — проекция. Значит переименование
меняет проекцию целиком: заголовок в frontmatter, имя файла-заметки, имя в
каждой ссылке `[[slug--id8]]` и список алиасов, чтобы старые ссылки
разрешались до переписывания. План строится до записи: человек видит, что
изменится, и только потом применяет.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from axislar_core.contracts import Entity, FacetValue

from nu.beta.public.internal import note_name
from nu.beta.public.reindex import ParsedNote

#: Сколько алиасов хранить в frontmatter.
ALIAS_LIMIT = 10

_WIKI_RE = re.compile(r"\[\[([^\]|#]*)((?:#[^\]|]*)?(?:\|[^\]]*)?)\]\]")


@dataclass(frozen=True, slots=True)
class NoteEdit:
    """Изменение заметки: путь и новое содержимое."""

    path: str
    text: str


@dataclass(frozen=True, slots=True)
class RenamePlan:
    """Что изменится при переименовании."""

    entity_id: str
    old_name: str
    new_name: str
    old_path: str
    new_path: str
    edits: tuple[NoteEdit, ...] = ()
    aliases: tuple[str, ...] = ()
    ambiguous: tuple[str, ...] = field(default_factory=tuple)

    def summary(self) -> str:
        parts = [
            f"{self.old_name} → {self.new_name}",
            f"файл: {self.old_path} → {self.new_path}",
            f"правок в файлах: {len(self.edits)}",
        ]
        if self.aliases:
            parts.append(f"алиасы: {', '.join(self.aliases)}")
        if self.ambiguous:
            parts.append(f"неоднозначных имён: {len(self.ambiguous)}")
        return ", ".join(parts)


def plan_rename(
    entity: Entity,
    new_name: str,
    notes: Iterable[ParsedNote],
    *,
    rename_file: bool = True,
) -> RenamePlan:
    """Спланировать переименование: заметка, ссылки и алиасы."""
    old_name = _display(entity)
    old_stem = note_name(entity).removesuffix(".md")
    new_entity = entity.model_copy(update={"facets": _facets_with_name(entity, new_name)})
    new_stem = note_name(new_entity).removesuffix(".md")
    aliases = tuple(_aliases(entity, old_name))
    ambiguous = tuple(
        note.path
        for note in notes
        if note.front.get("id") != entity.id
        and new_name in (note.front.get("name"), note.front.get("title"))
    )

    edits: list[NoteEdit] = []
    for note in notes:
        if note.front.get("id") == entity.id:
            # Собственная заметка: новое имя в frontmatter и новый файл.
            text = _rename_own_note(note.text, new_name)
            edits.append(NoteEdit(path=f"{new_stem}.md", text=text))
            continue
        updated = _rewrite_links(note.text, old_stem, new_stem)
        if updated != note.text:
            edits.append(NoteEdit(path=_target_path(note.path, old_stem, new_stem), text=updated))
    return RenamePlan(
        entity_id=str(entity.id),
        old_name=old_name,
        new_name=new_name,
        old_path=f"{old_stem}.md",
        new_path=f"{new_stem}.md",
        edits=tuple(edits),
        aliases=aliases,
        ambiguous=ambiguous,
    )


def apply_rename(plan: RenamePlan, data_dir: Path) -> tuple[Path, ...]:
    """Записать правки: сначала новые файлы, затем удалить старый."""
    root = Path(data_dir) / "notes"
    written: list[Path] = []
    for edit in plan.edits:
        target = root / edit.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(edit.text, encoding="utf-8")
        written.append(target)
    if plan.old_path != plan.new_path:
        old = root / plan.old_path
        if old.is_file():
            old.unlink()
    return tuple(written)


def _rewrite_links(text: str, old_stem: str, new_stem: str) -> str:
    def replace(match: re.Match[str]) -> str:
        target = match.group(1)
        rest = match.group(2)
        if target.strip() != old_stem:
            return match.group(0)
        return f"[[{new_stem}{rest}]]"

    return _WIKI_RE.sub(replace, text)


def _target_path(path: str, old_stem: str, new_stem: str) -> str:
    """Переименовать файл заметки, если это сама заметка целиком."""
    return f"{new_stem}.md" if path == f"{old_stem}.md" else path


def _aliases(entity: Entity, old_name: str) -> list[str]:
    existing: list[str] = []
    for value in entity.facets.get("aliases", ()):
        raw = getattr(value, "value", None)
        if isinstance(raw, str) and raw and raw not in existing:
            existing.append(raw)
    if old_name and old_name not in existing:
        existing.append(old_name)
    return existing[-ALIAS_LIMIT:]


def _facets_with_name(entity: Entity, new_name: str) -> Mapping[str, tuple[FacetValue, ...]]:
    from axislar_core.contracts import TextValue

    facets: dict[str, tuple[FacetValue, ...]] = dict(entity.facets)
    for axis in ("name", "title"):
        if axis in facets:
            facets[axis] = (TextValue(value=new_name),)
            return facets
    facets["name"] = (TextValue(value=new_name),)
    return facets


def _display(entity: Entity) -> str:
    for axis in ("name", "title", "filename"):
        for value in entity.facets.get(axis, ()):
            raw = getattr(value, "value", None)
            if isinstance(raw, str) and raw:
                return raw
    for scalar in ("name", "title", "filename"):
        raw = entity.scalars.get(scalar)
        if isinstance(raw, str) and raw:
            return raw
    return str(entity.id)[:8]


def _rename_own_note(text: str, new_name: str) -> str:
    """Поставить новое имя в frontmatter заметки, сохранив остальное."""
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if line.startswith("name:") or line.startswith("title:"):
            key = line.split(":", 1)[0]
            lines[index] = f"{key}: {new_name}"
            return "\n".join(lines)
    return text
