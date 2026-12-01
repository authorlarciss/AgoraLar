"""Внутреннее хранилище: заметки, зеркала и обратный разбор (ADR-0035).

Модель — источник истины, но во внутреннем режиме она материализуется в
обычные файлы: заметки в `notes/` — это настоящие `.md` (vault Obsidian),
frontmatter — истина для осей заметки, индекс — кэш. Представления
(`views/`) — сгенерированные симлинк-зеркала, только на чтение.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from axislar_core.contracts import (
    CategoricalValue,
    DateValue,
    Entity,
    MeasurableValue,
    ReferenceValue,
    TextValue,
)

from nu.beta.public.tree_export import slugify

#: Расширение заметок во внутреннем хранилище.
NOTE_SUFFIX = ".md"

#: Оси, которые пишутся в frontmatter заметки.
SKIP_AXES = frozenset({"path", "filename", "folder"})


@dataclass(frozen=True, slots=True)
class NoteFile:
    """Файл заметки: путь относительно `notes/` и содержимое."""

    path: str
    text: str


@dataclass(frozen=True, slots=True)
class ViewLink:
    """Симлинк представления: куда и откуда."""

    link: str
    target: str


@dataclass(frozen=True, slots=True)
class MaterializePlan:
    """Что будет записано во внутреннем хранилище."""

    notes: tuple[NoteFile, ...] = ()
    views: Mapping[str, tuple[ViewLink, ...]] = field(default_factory=dict)

    @property
    def note_paths(self) -> tuple[str, ...]:
        return tuple(note.path for note in self.notes)

    def summary(self) -> str:
        parts = [f"заметок: {len(self.notes)}"]
        for name, links in sorted(self.views.items()):
            parts.append(f"зеркал {name}: {len(links)}")
        return ", ".join(parts)


def note_name(entity: Entity) -> str:
    """Имя файла заметки: `slug--shortid.md` (ADR-0036)."""
    title = _display(entity)
    return f"{slugify(title)}--{entity.id[:8]}{NOTE_SUFFIX}"


def plan_materialize(
    entities: Iterable[Entity],
    *,
    views: Mapping[str, Sequence[str]] | None = None,
) -> MaterializePlan:
    """Спланировать заметки и зеркала по объектам модели."""
    items = [entity for entity in entities if entity.deleted_at is None]
    names: dict[str, str] = {str(entity.id): note_name(entity) for entity in items}
    notes: list[NoteFile] = []
    for entity in items:
        notes.append(NoteFile(path=names[str(entity.id)], text=_render_note(entity, names)))
    planned: dict[str, tuple[ViewLink, ...]] = {}
    for name, axes in (views or {}).items():
        planned[name] = _plan_view(items, axes, names)
    return MaterializePlan(notes=tuple(notes), views=planned)


def apply_materialize(plan: MaterializePlan, data_dir: Path) -> tuple[Path, ...]:
    """Записать заметки и пересоздать зеркала. Возвращает созданные пути."""
    root = Path(data_dir) / "notes"
    created: list[Path] = []
    root.mkdir(parents=True, exist_ok=True)
    for note in plan.notes:
        target = root / note.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(note.text, encoding="utf-8")
        created.append(target)
    for name, links in plan.views.items():
        view_root = Path(data_dir) / "views" / name
        if view_root.is_symlink() or view_root.is_file():
            view_root.unlink()
        view_root.mkdir(parents=True, exist_ok=True)
        for link in links:
            destination = view_root / link.link
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.is_symlink():
                destination.unlink()
            destination.symlink_to(Path(root) / link.target)
    return tuple(created)


def read_notes(data_dir: Path) -> tuple[str, ...]:
    """Перечислить заметки внутреннего хранилища (для reindex)."""
    root = Path(data_dir) / "notes"
    if not root.is_dir():
        return ()
    return tuple(
        sorted(path.relative_to(root).as_posix() for path in root.rglob(f"*{NOTE_SUFFIX}"))
    )


def _plan_view(
    entities: Sequence[Entity], axes: Sequence[str], names: Mapping[str, str]
) -> tuple[ViewLink, ...]:
    links: list[ViewLink] = []
    for entity in entities:
        parts: list[str] = []
        for axis in axes:
            values = entity.facets.get(axis)
            if not values:
                parts.append("_none")
                continue
            parts.append(_facet_text(axis, values[0]))
        links.append(
            ViewLink(link=str(PurePosixPath(*parts, names[entity.id])), target=names[entity.id])
        )
    return tuple(links)


def _render_note(entity: Entity, names: Mapping[str, str]) -> str:
    lines = ["---", f"id: {entity.id}", f"kind: {entity.kind}"]
    for axis, values in entity.facets.items():
        if axis in SKIP_AXES or not values:
            continue
        if all(isinstance(value, ReferenceValue) for value in values):
            continue
        if len(values) == 1:
            lines.append(f"{axis}: {_facet_text(axis, values[0])}")
        else:
            rendered = ", ".join(_facet_text(axis, value) for value in values)
            lines.append(f"{axis}: [{rendered}]")
    lines.extend(["---", "", f"# {_display(entity)}", ""])
    for axis, values in entity.facets.items():
        refs = [value for value in values if isinstance(value, ReferenceValue)]
        if not refs:
            continue
        rendered = ", ".join(f"[[{_link_name(names, value.target)}]]" for value in refs)
        lines.append(f"{axis}: {rendered}")
    lines.append("")
    return "\n".join(lines)


def _link_name(names: Mapping[str, str], target: str) -> str:
    name = names.get(target)
    return name.removesuffix(NOTE_SUFFIX) if name else str(target)[:8]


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
    return entity.id[:8]


def _facet_text(axis: str, value: object) -> str:
    if isinstance(value, DateValue):
        return datetime.fromtimestamp(value.value, tz=UTC).date().isoformat()
    if isinstance(value, MeasurableValue):
        return str(int(value.value)) if float(value.value).is_integer() else str(value.value)
    if isinstance(value, ReferenceValue):
        return str(value.target)
    if isinstance(value, (CategoricalValue, TextValue)):
        return value.value
    raw = getattr(value, "value", None)
    return str(raw) if raw is not None else ""


# ---------------------------------------------------------------- блобы (медиа)


@dataclass(frozen=True, slots=True)
class BlobFile:
    """Медиа в хранилище: путь относительно `media/blobs/` и метаданные."""

    path: str
    content_hash: str
    media_type: str
    size: int


def plan_blobs(entities: Iterable[Entity]) -> tuple[BlobFile, ...]:
    """Ссылки на артефакты объектов, у которых есть байты (ADR-0035 §4).

    Байты адресуются хэшем: один файл на хэш, сколько бы объектов на него ни
    ссылались. Расширение берётся из media_type, чтобы файл открывался.
    """
    seen: dict[str, BlobFile] = {}
    for entity in entities:
        if entity.deleted_at is not None:
            continue
        for reference in entity.artifacts.values():
            if reference.content_hash in seen:
                continue
            suffix = _suffix_for(reference.media_type)
            prefix = reference.content_hash[:2]
            seen[reference.content_hash] = BlobFile(
                path=f"{prefix}/{reference.content_hash}{suffix}",
                content_hash=reference.content_hash,
                media_type=reference.media_type,
                size=reference.size,
            )
    return tuple(seen[key] for key in sorted(seen))


async def apply_blobs(
    blobs: tuple[BlobFile, ...], engine: object, data_dir: Path
) -> tuple[Path, ...]:
    """Выгрузить байты артефактов в `media/blobs/` потоком."""
    root = Path(data_dir) / "media" / "blobs"
    written: list[Path] = []
    for blob in blobs:
        target = root / blob.path
        if target.is_file():
            continue
        stream = await engine.open_artifact(blob.content_hash)  # type: ignore[attr-defined]
        if stream is None:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("wb") as handle:
            while True:
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                handle.write(chunk)
        _write_sidecar(target, blob)
        written.append(target)
    return tuple(written)


def _write_sidecar(target: Path, blob: BlobFile) -> None:
    """Метаданные рядом с blob: переносимость без модели (ADR-0035 §4)."""
    import json

    sidecar = target.with_suffix(".json")
    data = {
        "content_hash": blob.content_hash,
        "media_type": blob.media_type,
        "size": target.stat().st_size,
    }
    sidecar.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _suffix_for(media_type: str) -> str:
    known = {
        "video/mp4": ".mp4",
        "video/webm": ".webm",
        "video/quicktime": ".mov",
        "image/png": ".png",
        "image/jpeg": ".jpg",
        "application/json": ".json",
        "text/plain": ".txt",
    }
    if media_type in known:
        return known[media_type]
    subtype = media_type.split("/", 1)[-1].split(";")[0].strip()
    allowed = subtype and all(char.isalnum() or char in "-+" for char in subtype)
    return f".{subtype}" if allowed else ""
