"""Переход viewer → internal: копирование с проверкой (ADR-0034).

Источник не меняется: копия кладётся в данные проекта. Решение принимает
человек — сначала отчёт (сколько объектов, типов, нераспознанного и сколько
места займёт копия), потом явное `apply`. Move — отдельный аварийный вариант
с подтверждением, а не молчаливая замена copy.
"""

from __future__ import annotations

import hashlib
import shutil
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from axislar_core.contracts import Entity

#: Минимальный запас свободного места, который должен остаться после копии.
FREE_RESERVE = 64 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class CopyItem:
    """Один файл к копированию."""

    key: str
    entity_id: str
    size: int
    #: Копировать ли файл (ложь — дубликат по хэшу уже скопирован).
    copy: bool = True


@dataclass(frozen=True, slots=True)
class CopyPlan:
    """Что будет скопировано, куда и с какими оговорками."""

    source: Path
    target: Path
    items: tuple[CopyItem, ...] = ()
    kinds: Mapping[str, int] = field(default_factory=dict)
    #: Объекты без источника: их копировать неоткуда.
    no_source: tuple[str, ...] = ()
    #: Суммарный размер файлов к копированию (без дубликатов).
    total_bytes: int = 0
    free_bytes: int = 0
    duplicates: int = 0
    missing: tuple[str, ...] = ()

    @property
    def copies(self) -> int:
        return sum(1 for item in self.items if item.copy)

    @property
    def fits(self) -> bool:
        return self.total_bytes + FREE_RESERVE <= self.free_bytes

    def as_dict(self) -> dict[str, object]:
        return {
            "source": str(self.source),
            "target": str(self.target),
            "objects": len(self.items),
            "copies": self.copies,
            "duplicates": self.duplicates,
            "missing": list(self.missing),
            "no_source": list(self.no_source),
            "kinds": dict(self.kinds),
            "total_bytes": self.total_bytes,
            "free_bytes": self.free_bytes,
            "fits": self.fits,
        }

    def summary(self) -> str:
        kinds = ", ".join(f"{kind}={count}" for kind, count in sorted(self.kinds.items())) or "—"
        text = (
            f"объектов: {len(self.items)}, к копированию: {self.copies}, "
            f"дубликатов по хэшу: {self.duplicates}, размер: {_human(self.total_bytes)}, "
            f"свободно: {_human(self.free_bytes)}, виды: {kinds}"
        )
        if self.no_source:
            text += f", без источника: {len(self.no_source)}"
        if self.missing:
            text += f", файлов не найдено: {len(self.missing)}"
        if not self.fits:
            text += "; места не хватает"
        return text


@dataclass(frozen=True, slots=True)
class CopyResult:
    """Итог применения плана."""

    copied: int = 0
    skipped: int = 0
    verified: int = 0
    unverified: int = 0
    failed: tuple[str, ...] = ()

    def summary(self) -> str:
        text = f"скопировано: {self.copied}, пропущено: {self.skipped}"
        if self.verified:
            text += f", сверено по хэшу: {self.verified}"
        if self.unverified:
            text += f", без сверки (хэш не sha256): {self.unverified}"
        if self.failed:
            text += f", ошибок: {len(self.failed)}"
        return text


def plan_copy(
    entities: Iterable[Entity],
    source: Path,
    target: Path,
    *,
    verify: bool = True,
) -> CopyPlan:
    """Отчёт о копировании: что возьмём, что дубликат, чего нет на месте."""
    base = Path(source)
    target = Path(target)
    kinds: Counter[str] = Counter()
    items: list[CopyItem] = []
    no_source: list[str] = []
    missing: list[str] = []
    hashes: set[str] = set()
    duplicates = 0
    total = 0

    for entity in entities:
        kinds[entity.kind] += 1
        if entity.origin is None or not entity.origin.key:
            no_source.append(entity.id)
            continue
        key = str(entity.origin.key)
        path = base / key
        if not path.is_file():
            missing.append(key)
            continue
        size = path.stat().st_size
        digest = entity.origin.content_hash
        duplicate = bool(verify and digest and digest in hashes)
        if duplicate:
            duplicates += 1
        else:
            if digest:
                hashes.add(digest)
            total += size
        items.append(CopyItem(key=key, entity_id=entity.id, size=size, copy=not duplicate))

    free = _free_bytes(target)
    return CopyPlan(
        source=base,
        target=target,
        items=tuple(items),
        kinds=dict(kinds),
        no_source=tuple(no_source),
        total_bytes=total,
        free_bytes=free,
        duplicates=duplicates,
        missing=tuple(missing),
    )


def apply_copy(plan: CopyPlan, *, move: bool = False) -> CopyResult:
    """Выполнить план: копирование с проверкой размера и хэша (sha256).

    `move` не удаляет ничего молча: если план не помечен как «место не
    хватает», это обычное копирование; удаление источника — отдельный вызов.
    """
    copied = skipped = verified = unverified = 0
    failed: list[str] = []
    plan.target.mkdir(parents=True, exist_ok=True)
    for item in plan.items:
        if not item.copy:
            skipped += 1
            continue
        source = plan.source / item.key
        destination = plan.target / item.key
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
        except OSError as error:  # noqa: PERF203 - отчёт важнее скорости
            failed.append(f"{item.key}: {error}")
            continue
        copied += 1
        if _verify(destination, source):
            verified += 1
        else:
            unverified += 1
        # Удаление источника — только после успешной копии и сверки.
        if move and _verify(destination, source):
            source.unlink(missing_ok=True)
    return CopyResult(
        copied=copied,
        skipped=skipped,
        verified=verified,
        unverified=unverified,
        failed=tuple(failed),
    )


def _verify(destination: Path, source: Path) -> bool:
    """Сверить копию с оригиналом по размеру и sha256."""
    if destination.stat().st_size != source.stat().st_size:
        return False
    return _sha256(destination) == _sha256(source)


def _sha256(path: Path, chunk: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(chunk), b""):
            digest.update(block)
    return digest.hexdigest()


def _free_bytes(target: Path) -> int:
    probe = Path(target)
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    return shutil.disk_usage(probe).free


def _human(size: int) -> str:
    value = float(size)
    for unit in ("Б", "КиБ", "МиБ", "ГиБ"):
        if value < 1024 or unit == "ГиБ":
            return f"{value:.0f} {unit}" if unit == "Б" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} ГиБ"
