"""Анализатор структуры дерева: отчёт для ручной разметки (ADR-0041).

Модуль ничего не решает за человека: он считает, что видно в дереве —
глубины, заполненность уровней, число разных значений, выбивающиеся файлы и
различия между соседними поддеревьями. Разметку (какие уровни становятся
осями) делает человек, глядя на этот отчёт.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import PurePosixPath

#: Доля файлов с доминирующей глубиной, при которой поддерево считается
#: «ровным по глубине». Это подсказка для отчёта, а не вердикт.
FILL_THRESHOLD = 0.95

#: Сколько разных значений уровня показывать примером.
TOP_VALUES = 5


@dataclass(frozen=True, slots=True)
class LevelStat:
    """Статистика одного уровня вложенности внутри поддерева."""

    index: int
    filled: int
    total: int
    distinct: int
    top: tuple[str, ...] = ()

    @property
    def fill_ratio(self) -> float:
        return self.filled / self.total if self.total else 0.0


@dataclass(frozen=True, slots=True)
class ZoneCandidate:
    """Поддерево, которое выглядит ровным: кандидат в зону, не решение."""

    path: str
    objects: int
    depth: int
    depth_share: float
    levels: tuple[LevelStat, ...]
    outliers: tuple[str, ...] = ()
    different_from_siblings: bool = False
    #: Ветка без внутренних уровней: объекты лежат прямо в ней (ADR-0043).
    flat: bool = False


@dataclass(frozen=True, slots=True)
class StructureReport:
    """Что видно в дереве. Решение о разметке принимает человек."""

    root_objects: int = 0
    depth_histogram: Mapping[int, int] = field(default_factory=dict)
    zones: tuple[ZoneCandidate, ...] = ()
    conflicts: tuple[str, ...] = ()
    #: Файлы, которые не попали ни в одну зону: их размечает человек.
    uncovered: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {
            "objects": self.root_objects,
            "depth_histogram": dict(sorted(self.depth_histogram.items())),
            "conflicts": list(self.conflicts),
            "uncovered": list(self.uncovered),
            "zones": [
                {
                    "path": zone.path,
                    "objects": zone.objects,
                    "depth": zone.depth,
                    "depth_share": round(zone.depth_share, 3),
                    "levels": [
                        {
                            "index": level.index,
                            "fill": round(level.fill_ratio, 3),
                            "distinct": level.distinct,
                            "top": list(level.top),
                        }
                        for level in zone.levels
                    ],
                    "outliers": list(zone.outliers),
                    "different_from_siblings": zone.different_from_siblings,
                    "flat": zone.flat,
                }
                for zone in self.zones
            ],
        }

    def summary(self, limit: int = 5) -> str:
        """Короткая строка для CLI: что нашлось и сколько осталось решать."""
        lines = [f"объектов: {self.root_objects}"]
        if self.depth_histogram:
            hist = ", ".join(
                f"{depth} ур.: {count}" for depth, count in sorted(self.depth_histogram.items())
            )
            lines.append(f"глубины: {hist}")
        lines.append(f"кандидатов в зоны: {len(self.zones)}")
        for zone in self.zones[:limit]:
            levels = "; ".join(
                f"{level.index}: {', '.join(level.top) or '—'} ({level.fill_ratio:.0%})"
                for level in zone.levels
            )
            mark = " ≠ соседи" if zone.different_from_siblings else ""
            if zone.flat:
                mark += " (без внутренних уровней)"
            lines.append(
                f"  {zone.path or '.'}: {zone.objects} объектов, глубина {zone.depth}{mark}"
            )
            if levels:
                lines.append(f"    уровни: {levels}")
            if zone.outliers:
                lines.append(f"    выбиваются: {len(zone.outliers)}")
        if len(self.zones) > limit:
            lines.append(f"  … ещё {len(self.zones) - limit}")
        if self.uncovered:
            lines.append(f"не размечено (вне зон): {len(self.uncovered)}")
            for item in self.uncovered[:limit]:
                lines.append(f"  {item}")
        for conflict in self.conflicts[:limit]:
            lines.append(f"  различие: {conflict}")
        lines.append("решение о разметке — за человеком: анализатор только предлагает")
        return "\n".join(lines)


def analyze_tree(
    paths: Iterable[str],
    *,
    min_objects: int = 2,
    fill_threshold: float = FILL_THRESHOLD,
) -> StructureReport:
    """Построить отчёт по относительным путям файлов источника."""
    files: dict[tuple[str, ...], list[PurePosixPath]] = defaultdict(list)
    for raw in paths:
        relative = PurePosixPath(raw)
        files[relative.parent.parts].append(relative)
    if not files:
        return StructureReport()

    hist: Counter[int] = Counter()
    for directory, items in files.items():
        hist[len(directory)] += len(items)  # глубина каталогов, где лежат объекты
    depth_histogram = {depth: count for depth, count in hist.items() if count}

    under = _subtree_files(files)
    candidates = [
        zone
        for directory, items in sorted(under.items())
        if (zone := _candidate(directory, items, min_objects, fill_threshold)) is not None
    ]
    minimal = _minimal(candidates)
    different = _sibling_differences(minimal)
    zones = tuple(
        ZoneCandidate(
            path=zone.path,
            objects=zone.objects,
            depth=zone.depth,
            depth_share=zone.depth_share,
            levels=zone.levels,
            outliers=zone.outliers,
            different_from_siblings=zone.path in different,
            flat=zone.flat,
        )
        for zone in minimal
    )
    conflicts = tuple(
        f"{parent or '.'}: соседи различаются ({', '.join(names)})"
        for parent, names in sorted(different.items())
    )
    return StructureReport(
        root_objects=sum(depth_histogram.values()),
        depth_histogram=depth_histogram,
        zones=zones,
        conflicts=conflicts,
        uncovered=_uncovered(files, zones),
    )


def _uncovered(
    files: Mapping[tuple[str, ...], list[PurePosixPath]],
    zones: tuple[ZoneCandidate, ...],
) -> tuple[str, ...]:
    """Файлы, не покрытые ни одной зоной (человеку остаётся разметить их)."""
    if any(not zone.path for zone in zones):
        return ()
    result: list[str] = []
    for directory, items in sorted(files.items()):
        for item in items:
            inside = False
            for zone in zones:
                prefix = tuple(zone.path.split("/")) if zone.path else ()
                depth = len(directory) - len(prefix)
                if directory[: len(prefix)] == prefix and depth == zone.depth:
                    inside = True
                    break
            if not inside:
                result.append(item.as_posix())
    return tuple(result)


def _subtree_files(
    files: Mapping[tuple[str, ...], list[PurePosixPath]],
) -> dict[tuple[str, ...], list[PurePosixPath]]:
    """Файлы, сгруппированные по каждому предку (включая сам каталог)."""
    under: dict[tuple[str, ...], list[PurePosixPath]] = defaultdict(list)
    for directory, items in files.items():
        for size in range(len(directory) + 1):
            under[directory[:size]].extend(items)
    return under


def _candidate(
    directory: tuple[str, ...],
    items: list[PurePosixPath],
    min_objects: int,
    fill_threshold: float,
) -> ZoneCandidate | None:
    if len(items) < min_objects:
        return None
    depths = Counter(len(item.parent.parts) - len(directory) for item in items)
    depth, dominant = depths.most_common(1)[0]
    share = dominant / len(items)
    if share < fill_threshold:
        return None
    levels = []
    for index in range(depth):
        values = Counter(
            item.parent.parts[len(directory) + index]
            for item in items
            if len(item.parent.parts) > len(directory) + index
        )
        levels.append(
            LevelStat(
                index=index,
                filled=sum(values.values()),
                total=dominant,
                distinct=len(values),
                top=tuple(name for name, _ in values.most_common(TOP_VALUES)),
            )
        )
    outliers = tuple(
        item.as_posix() for item in items if len(item.parent.parts) - len(directory) != depth
    )
    return ZoneCandidate(
        path="/".join(directory),
        objects=dominant,
        depth=depth,
        depth_share=share,
        levels=tuple(levels),
        outliers=outliers,
        flat=depth == 0,
    )


def _minimal(candidates: list[ZoneCandidate]) -> list[ZoneCandidate]:
    """Оставить самые верхние кандидаты: вложенные уже покрыты родителем."""

    root_zone = next((zone for zone in candidates if not zone.path and not zone.flat), None)
    if root_zone is not None:
        # Корень покрывает всё дерево: вложенные кандидаты ему не противоречат.
        return [root_zone]

    def covered(child: ZoneCandidate) -> bool:
        return any(
            other is not child
            and other.path
            and (child.path == other.path or child.path.startswith(f"{other.path}/"))
            for other in candidates
        )

    return [zone for zone in candidates if not covered(zone)]


def _sibling_differences(zones: list[ZoneCandidate]) -> dict[str, list[str]]:
    """Где соседи одного родителя выглядят по-разному (глубина или набор уровней)."""
    groups: dict[str, list[ZoneCandidate]] = defaultdict(list)
    for zone in zones:
        parent, _, _ = zone.path.rpartition("/")
        groups[parent].append(zone)
    different: dict[str, list[str]] = {}
    for parent, siblings in groups.items():
        signatures = {
            (zone.depth, tuple(level.distinct for level in zone.levels)) for zone in siblings
        }
        if len(signatures) > 1:
            different[parent] = [zone.path.rpartition("/")[2] or zone.path for zone in siblings]
    return different
