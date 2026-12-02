"""Файловое дерево как источник объектов AxisLar.

Путь и имя файла — единственные входные данные. Дерево **не
изменяется**: источник только читает.

Раскладка по осям задаётся конфигом `levels` (имена осей по уровням
каталогов); последний уровень трактуется как `title`, из которого
выделяется код (`VTA Cyberpunk` → `code=VTA`, `title=Cyberpunk`).
Код сверяется с осью `section` по карте `codes` — рассогласование
попадает в `warnings`, но объект всё равно импортируется (ADR-0016:
адаптер сообщает, а не решает молча).

Имя файла разбирается набором шаблонов: автор и метка времени, где они
есть; иначе объект остаётся разреженным (без `author`/`taken_at`).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from axislar_core.contracts import (
    CategoricalValue,
    Entity,
    FacetOwner,
    FacetValue,
    IEntitySource,
    MeasurableValue,
    Origin,
    TextValue,
    entity_id_for,
)

#: Контракт ядра, с которым совместим плагин.
REQUIRES_CONTRACT = ">=8,<9"

#: Оси по умолчанию: пять уровней каталогов.
DEFAULT_LEVELS = ("owner", "media", "shelf", "section", "title")

#: Расширения, которые считаются объектами.
DEFAULT_SUFFIXES = (".mp4", ".webm", ".mov", ".mkv", ".jpg", ".jpeg", ".png")

#: Размер частичного хэша (голова и хвост файла).
HASH_CHUNK = 64 * 1024

# Код — 1–4 заглавные буквы: «V» (Video) и «VT» (Video.Treat) тоже коды.
_CODE_RE = re.compile(r"^(?P<code>[A-Z]{1,4})\s+(?P<title>.+)$")

_NAME_PATTERNS = (
    re.compile(
        r"^(?P<author>.+?)__(?P<date>\d{4}-\d{2}-\d{2}-\d{2}-\d{2}-\d{2})_(?P<epoch>\d{9,})$"
    ),
    re.compile(
        r"^(?P<author>.+?)_(?P<date>\d{4}-\d{2}-\d{2}-\d{2}-\d{2}-\d{2})_(?P<epoch>\d{9,})$"
    ),
    re.compile(r"^(?P<author>.+?)_(?P<epoch>\d{9,})$"),
)


@dataclass(slots=True)
class FilesystemSource(IEntitySource):
    """Источник поверх каталога."""

    root: Path
    source_id: str
    levels: tuple[str, ...] = DEFAULT_LEVELS
    codes: Mapping[str, str] = field(default_factory=dict)
    suffixes: tuple[str, ...] = DEFAULT_SUFFIXES
    #: Короткий путь — законный случай (ADR-0040): файл лежит выше, чем
    #: ожидает профиль (эдит сразу по нескольким персонажам — в родительской
    #: папке). Оси заполняются по позиции от корня, недостающие остаются
    #: разреженными, `title` берётся из имени файла.
    allow_short: bool = True
    #: Разрешить более глубокие пути (ADR-0041): уровни заполняются по
    #: позиции, лишние сегменты уходят в предупреждение, а профиль может
    #: превратить их в отдельную ось ("редкая глубина").
    allow_deep: bool = False
    #: Снимать легаси-код из начала названия (ADR-0041 §5). По умолчанию
    #: включено: иначе «название страны» в разных подграфах не совпадёт.
    strip_codes: bool = True
    #: Ось для снятого кода (ADR-0047): «V», «VT». Пусто — только снимать.
    code_axis: str = ""
    #: Отдавать `path`/`filename` текстовыми осями, а не только скалярами
    #: (ADR-0044, B3). Включается профилем; скаляры пока остаются для
    #: совместимости и уйдут после перевода продукта.
    text_axes: bool = False
    warnings: list[str] = field(default_factory=list)
    #: Код из названия раскладывается в оси: `VTA → {type: video, ...}`.
    code_axes: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    #: Сколько названий изменено чисткой (для отчёта) и примеры.
    stripped: int = 0
    stripped_examples: list[str] = field(default_factory=list)
    #: Коды, для которых нет разложения в оси (одно предупреждение на прогон).
    unmapped_codes: list[str] = field(default_factory=list)

    def describe(self) -> str:
        return f"filesystem:{self.root} (source_id={self.source_id})"

    async def scan(self) -> AsyncIterator[Entity]:
        self.warnings = []
        self.stripped = 0
        self.stripped_examples = []
        self.unmapped_codes = []
        for path in sorted(self.root.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in self.suffixes:
                continue
            entity = self._build(path)
            if entity is not None:
                yield entity
        if self.unmapped_codes:
            codes = ", ".join(sorted(set(self.unmapped_codes)))
            self.warnings.append(
                f"коды без разложения в оси (code_axes): {codes} — названия очищены, осей не добавлено"
            )
        if not self.strip_codes:
            self.warnings.append("чистка легаси-кодов отключена профилем: названия как в дереве")

    # ------------------------------------------------------------- построение

    def _build(self, path: Path) -> Entity | None:
        relative = path.relative_to(self.root)
        key = relative.as_posix()
        parts = relative.parts[:-1]

        if len(parts) > len(self.levels):
            if not self.allow_deep:
                self.warnings.append(
                    f"{key}: дерево глубже ожидаемого — {len(parts)} уровней против "
                    f"{len(self.levels)}; объект пропущен"
                )
                return None
            self.warnings.append(
                f"{key}: дерево глубже ожидаемого — лишние уровни: "
                f"{'/'.join(parts[len(self.levels) :])}"
            )
        if len(parts) < len(self.levels) and not self.allow_short:
            self.warnings.append(
                f"{key}: ожидалось {len(self.levels)} уровней каталогов, найдено {len(parts)}"
            )
            return None

        facets: dict[str, tuple[FacetValue, ...]] = {}
        for level, value in zip(self.levels, parts, strict=False):
            facets[level] = (CategoricalValue(value=value),)

        # Название — только если человек объявил ось `title` (ADR-0042).
        # Техническое имя файла живёт в скаляре `filename`, а не в названии.
        if "title" in self.levels and "title" not in facets:
            facets["title"] = (CategoricalValue(value=path.stem),)
            self.warnings.append(
                f"{key}: короткий путь ({len(parts)} из {len(self.levels)} уровней) — "
                f"title взят из имени файла, остальные оси разреженные"
            )

        # Коды снимаются на всех уровнях глубины (ADR-0047), а не только с title.
        self._strip_codes(key, facets)
        if self.text_axes:
            facets["path"] = (TextValue(value=key),)
            facets["filename"] = (TextValue(value=path.name),)

        author, taken_at = parse_filename(path.stem)
        if author:
            facets["author"] = (CategoricalValue(value=author),)
        if taken_at is not None:
            facets["taken_at"] = (MeasurableValue(value=taken_at, unit="s"),)
        facets["format"] = (CategoricalValue(value=path.suffix.lower().lstrip(".")),)

        return Entity(
            id=entity_id_for(self.source_id, key),
            kind="video" if path.suffix.lower() in {".mp4", ".webm", ".mov", ".mkv"} else "image",
            scalars={} if self.text_axes else {"path": key, "filename": path.name},
            facets=facets,
            owners={axis: FacetOwner.SOURCE for axis in facets},
            origin=Origin(
                source_id=self.source_id,
                key=key,
                content_hash=partial_hash(path),
                hash_algo=f"partial-sha256-{HASH_CHUNK}",
            ),
        )

    def _strip_codes(self, key: str, facets: dict[str, tuple[FacetValue, ...]]) -> None:
        """Снять коды со всех уровней глубины и записать код объекта (ADR-0047).

        `V Treat` → `section="Treat"`, код `V`; `VT Anime` → `section="Anime"`,
        код `VT`. Ось кода (`code_axis` из профиля) получает код последнего
        уровня — он и есть «код объекта». Если код есть в `code_axes`, вместо
        оси он раскладывается в объявленные оси (ADR-0042).
        """
        if not self.strip_codes or not self.levels:
            return
        stripped: list[tuple[str, str]] = []
        for level in self.levels:
            values = facets.get(level)
            if not values or not isinstance(values[0], CategoricalValue):
                continue
            match = _CODE_RE.match(values[0].value)
            if match is None:
                if level == self.levels[-1]:
                    self.warnings.append(f"{key}: в названии каталога нет кода (VTA/VTG/...)")
                continue
            code = match.group("code")
            title = match.group("title").strip()
            if not title:
                continue
            facets[level] = (CategoricalValue(value=title),)
            stripped.append((level, code))
            self.stripped += 1
            if len(self.stripped_examples) < 3:
                self.stripped_examples.append(f"{values[0].value} → {title}")
        if not stripped:
            return
        _, leaf_code = stripped[-1]
        mapping = self.code_axes.get(leaf_code)
        if mapping:
            for axis, value in mapping.items():
                facets.setdefault(axis, (CategoricalValue(value=value),))
            return
        if self.code_axis:
            if self.code_axis not in facets:
                facets[self.code_axis] = (CategoricalValue(value=leaf_code),)
        else:
            self.unmapped_codes.append(leaf_code)
        expected = self.codes.get(leaf_code)
        section = facets.get("section", ())
        if (
            expected is not None
            and section
            and isinstance(section[0], CategoricalValue)
            and expected.lower() != section[0].value.lower()
        ):
            self.warnings.append(
                f"{key}: код {leaf_code} ожидает раздел {expected!r}, "
                f"а в дереве {section[0].value!r}"
            )


# ------------------------------------------------------------------- утилиты


#: Масштаб метки времени в зависимости от разрядности (мс/мкс/нс).
_EPOCH_SCALE = {10: 1.0, 13: 1e3, 16: 1e6, 19: 1e9}

#: Правдоподобный диапазон дат: 1990-01-01 … 2100-01-01.
#: Разрядность ещё не означает «время»: 10-значное число в имени файла может
#: быть чем угодно (в архиве владельца так появился 2194 год).
PLAUSIBLE_FROM = 631_152_000.0
PLAUSIBLE_TO = 4_102_444_800.0


def epoch_to_seconds(epoch: str) -> float | None:
    """Привести метку времени из имени файла к секундам.

    Разрядность варьируется: 10 знаков — секунды, 13 — миллисекунды,
    16 — микросекунды, 19 — наносекунды.
    """
    scale = _EPOCH_SCALE.get(len(epoch))
    if scale is None:
        return None
    seconds = int(epoch) / scale
    if not PLAUSIBLE_FROM <= seconds <= PLAUSIBLE_TO:
        return None
    return seconds


def parse_filename(stem: str) -> tuple[str | None, float | None]:
    """Автор и метка времени (в секундах) из имени файла."""
    for pattern in _NAME_PATTERNS:
        match = pattern.match(stem)
        if match is None:
            continue
        author = match.group("author").strip(" _.-") or None
        epoch = match.groupdict().get("epoch")
        taken_at = epoch_to_seconds(epoch) if epoch else None
        return author, taken_at
    return None, None


def partial_hash(path: Path, chunk: int = HASH_CHUNK) -> str:
    """Хэш содержимого: размер + голова + хвост (быстро для больших файлов)."""
    size = path.stat().st_size
    digest = hashlib.sha256()
    digest.update(str(size).encode())
    with path.open("rb") as handle:
        digest.update(handle.read(chunk))
        if size > chunk:
            handle.seek(max(chunk, size - chunk))
            digest.update(handle.read(chunk))
    return digest.hexdigest()


def create(options: Mapping[str, Any]) -> FilesystemSource:
    """Фабрика из настроек плагина."""
    root = options.get("root")
    source_id = options.get("source_id")
    if not root:
        raise ValueError("filesystem source requires 'root'")
    if not source_id:
        raise ValueError("filesystem source requires 'source_id'")

    levels = options.get("levels")
    codes = options.get("codes")
    suffixes = options.get("suffixes")
    allow_short = options.get("allow_short", True)
    strip_codes = options.get("strip_codes", True)
    allow_deep = options.get("allow_deep", False)
    text_axes = options.get("text_axes", False)
    code_axes_raw = options.get("code_axes") or {}
    code_axis = str(options.get("code_axis") or "")
    return FilesystemSource(
        root=Path(str(root)),
        source_id=str(source_id),
        levels=tuple(str(level) for level in levels) if levels else DEFAULT_LEVELS,
        codes={str(key): str(value) for key, value in (codes or {}).items()},
        suffixes=tuple(str(item) for item in suffixes) if suffixes else DEFAULT_SUFFIXES,
        allow_short=bool(allow_short),
        strip_codes=bool(strip_codes),
        allow_deep=bool(allow_deep),
        text_axes=bool(text_axes),
        code_axis=code_axis,
        code_axes={
            str(code): {str(axis): str(value) for axis, value in dict(mapping).items()}
            for code, mapping in dict(code_axes_raw).items()
        },
    )


def plugin() -> dict[str, Any]:
    """Манифест плагина обычными данными (ADR-0013)."""
    return {"requires_contract": REQUIRES_CONTRACT, "factory": create}


__all__ = [
    "DEFAULT_LEVELS",
    "DEFAULT_SUFFIXES",
    "REQUIRES_CONTRACT",
    "FilesystemSource",
    "create",
    "epoch_to_seconds",
    "parse_filename",
    "partial_hash",
    "plugin",
]
