"""Профиль источника: правила разбора дерева (ADR-0038, ADR-0039).

Здесь только чистые правила: что исключить, какой `kind`, какие оси дают
уровни каталогов. Ни чтения файлов, ни записи: адаптер источника остаётся
ответственным за байты, профиль — за смысл.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import replace
from pathlib import PurePosixPath

from nu.psi.contracts.alpha import DepthLevel, SourceProfile, ZoneProfile
from nu.psi.contracts.iota import ProfileError


def validate_profile(profile: SourceProfile) -> None:
    """Проверить профиль перед применением.

    Ошибки — то, что нельзя разобрать молча: пустые имена, повтор оси,
    шаблон, который не является строкой. Разреженность ошибкой не считается.
    """
    if not profile.name.strip():
        raise ProfileError("профиль: пустое имя")
    if not profile.source.strip():
        raise ProfileError(f"профиль {profile.name!r}: не указан источник")
    if not profile.default_kind.strip():
        raise ProfileError(f"профиль {profile.name!r}: пустой default_kind")
    seen: set[str] = set()
    for level in profile.depth:
        if not level.axis.strip():
            raise ProfileError(f"профиль {profile.name!r}: пустое имя оси в depth")
        if level.axis in seen:
            raise ProfileError(f"профиль {profile.name!r}: ось {level.axis!r} встречается дважды")
        seen.add(level.axis)
        if not level.glob.strip():
            raise ProfileError(f"профиль {profile.name!r}: пустой шаблон у оси {level.axis!r}")
    for suffix, kind in profile.kind_by_suffix.items():
        if not suffix.startswith(".") or len(suffix) < 2:
            raise ProfileError(
                f"профиль {profile.name!r}: суффикс {suffix!r} должен начинаться с точки"
            )
        if not kind.strip():
            raise ProfileError(f"профиль {profile.name!r}: пустой kind для {suffix!r}")
    for pattern in profile.exclude:
        if not pattern.strip():
            raise ProfileError(f"профиль {profile.name!r}: пустой шаблон в exclude")
    for axis in (profile.tags_axis, profile.links_axis):
        if axis is not None and not axis.strip():
            raise ProfileError(f"профиль {profile.name!r}: пустое имя оси в tags_axis/links_axis")
    seen_matches: set[str] = set()
    for zone in profile.zones:
        if not zone.matches:
            raise ProfileError(f"профиль {profile.name!r}: у зоны нет match")
        for pattern in zone.matches:
            if not pattern.strip():
                raise ProfileError(f"профиль {profile.name!r}: пустой match у зоны")
            if pattern in seen_matches:
                raise ProfileError(f"профиль {profile.name!r}: зона {pattern!r} объявлена дважды")
            seen_matches.add(pattern)
        zone_axes = [level.axis for level in zone.depth]
        if len(set(zone_axes)) != len(zone_axes):
            raise ProfileError(
                f"профиль {profile.name!r}: в зоне {zone.matches[0]!r} ось повторяется"
            )
        if zone.extra is not None:
            if not zone.extra.axis.strip():
                raise ProfileError(
                    f"профиль {profile.name!r}: пустая ось в extra зоны {zone.matches[0]!r}"
                )
            if zone.extra.axis in zone_axes:
                raise ProfileError(
                    f"профиль {profile.name!r}: ось {zone.extra.axis!r} в extra совпадает с уровнем зоны"
                )
        if zone.kind is not None and not zone.kind.strip():
            raise ProfileError(f"профиль {profile.name!r}: пустой kind у зоны {zone.matches[0]!r}")
        for pattern in zone.exclude:
            if not pattern.strip():
                raise ProfileError(f"профиль {profile.name!r}: пустой шаблон exclude в зоне")


def with_zone(profile: SourceProfile, zone: ZoneProfile) -> SourceProfile:
    """Профиль с добавленной зоной; повтор шаблона — ошибка, а не тихая замена."""
    taken = {pattern for item in profile.zones for pattern in item.matches}
    clash = [pattern for pattern in zone.matches if pattern in taken]
    if clash:
        raise ProfileError(
            f"профиль {profile.name!r}: шаблон {clash[0]!r} уже размечен — "
            "измени его через конфиг, если нужно иначе"
        )
    updated = replace(profile, zones=(*profile.zones, zone))
    validate_profile(updated)
    return updated


def select_zone(profile: SourceProfile, directory: PurePosixPath) -> tuple[ZoneProfile, str] | None:
    """Зона и подошедший шаблон: выигрывает самая специфичная.

    Зона — поддерево: правило действует и глубже шаблона. Специфичность —
    длина фиксированного префикса шаблона; при равенстве остаётся первая
    объявленная, чтобы результат не зависел от порядка файлов.
    """
    label = directory.as_posix() if directory.as_posix() != "." else ""
    path = PurePosixPath(label)
    best: tuple[int, int, ZoneProfile, str] | None = None
    for order, zone in enumerate(profile.zones):
        for pattern in zone.matches:
            if not (path.full_match(pattern) or path.full_match(f"{pattern}/**")):
                continue
            fixed = len(zone_pattern_prefix(pattern))
            if best is None or fixed > best[0]:
                best = (fixed, order, zone, pattern)
    if best is None:
        return None
    return best[2], best[3]


def zone_depth(profile: SourceProfile, zone: ZoneProfile | None) -> tuple[DepthLevel, ...]:
    """Уровни разбора: свои у зоны, иначе общие у профиля."""
    if zone is not None and zone.depth:
        return zone.depth
    return profile.depth


def zone_kind(profile: SourceProfile, zone: ZoneProfile | None, suffix: str) -> str:
    """Вид объекта: явный у зоны, иначе по суффиксу профиля."""
    if zone is not None and zone.kind:
        return zone.kind
    return kind_for(profile, suffix)


def zone_excludes(
    profile: SourceProfile, zone: ZoneProfile | None, relative: PurePosixPath
) -> bool:
    """Исключение с учётом правил зоны."""
    if is_excluded(profile, relative):
        return True
    return zone is not None and any(relative.full_match(pattern) for pattern in zone.exclude)


#: Символы, которые делают сегмент шаблоном, а не фиксированным префиксом.
_GLOB_CHARS = frozenset("*?[")


def zone_pattern_prefix(pattern: str) -> tuple[str, ...]:
    """Фиксированный префикс шаблона: уровни считаются от него."""
    parts: list[str] = []
    for part in PurePosixPath(pattern).parts:
        if _GLOB_CHARS & set(part):
            break
        parts.append(part)
    return tuple(parts)


def zone_directories(pattern: str, directories: Sequence[str]) -> tuple[str, ...] | None:
    """Каталоги объекта относительно начала зоны (None — объект вне зоны)."""
    prefix = zone_pattern_prefix(pattern)
    if tuple(directories[: len(prefix)]) != prefix:
        return None
    return tuple(directories[len(prefix) :])


def extra_facet(
    profile: SourceProfile,
    zone: ZoneProfile | None,
    directories: Sequence[str],
    *,
    pattern: str = "",
) -> tuple[str, str] | None:
    """Ось из редкого более глубокого уровня: только у тех объектов, где он есть.

    Уровень берётся позиционно: сразу после уровней зоны плюс `offset`.
    """
    if zone is None or zone.extra is None:
        return None
    inside = zone_directories(pattern or zone.matches[0], directories)
    if inside is None:
        return None
    depth = len(zone_depth(profile, zone))
    index = depth + zone.extra.offset
    if len(inside) <= index:
        return None
    return zone.extra.axis, inside[index]


def is_excluded(profile: SourceProfile, relative: PurePosixPath) -> bool:
    """Файл или каталог исключён профилем.

    Шаблоны якорные и сравниваются с путём от корня источника: `*` не
    пересекает границу каталога, `**` пересекает (путь — `PurePosixPath`,
    сверка — `full_match`). `templates/**` — каталог верхнего уровня,
    `**/templates/**` — на любой глубине.
    """
    return any(relative.full_match(pattern) for pattern in profile.exclude)


def kind_for(profile: SourceProfile, suffix: str) -> str:
    """Вид объекта по расширению файла; иначе — вид по умолчанию."""
    return profile.kind_by_suffix.get(suffix.lower(), profile.default_kind)


def axes_for(
    profile: SourceProfile,
    directories: Sequence[str],
    *,
    where: str = "",
    depth: tuple[DepthLevel, ...] | None = None,
) -> tuple[dict[str, tuple[str, ...]], list[str]]:
    """Значения осей по уровням каталогов и предупреждения о несоответствиях.

    Недостающие уровни — разреженность, это норма. Лишние уровни и сегмент,
    не подошедший под шаблон, попадают в предупреждения: объект всё равно
    импортируется (ADR-0016 — адаптер сообщает, а не решает молча).
    """
    levels = profile.depth if depth is None else depth
    facets: dict[str, tuple[str, ...]] = {}
    warnings: list[str] = []
    label = where or "/".join(directories) or "."
    for level, segment in zip(levels, directories, strict=False):
        facets[level.axis] = (segment,)
        if level.glob != "*" and not PurePosixPath(segment).full_match(level.glob):
            warnings.append(
                f"{label}: сегмент {segment!r} не подходит под шаблон {level.glob!r} "
                f"оси {level.axis!r}"
            )
    if len(directories) > len(levels):
        extra = "/".join(directories[len(levels) :])
        warnings.append(
            f"{label}: дерево глубже профиля — {len(directories)} уровней против "
            f"{len(levels)}; лишние уровни: {extra}"
        )
    return facets, warnings


def depth_axes(profile: SourceProfile) -> tuple[DepthLevel, ...]:
    """Уровни профиля в порядке от корня (для отчётов и проверок схемы)."""
    return profile.depth


def axis_names(profile: SourceProfile) -> tuple[str, ...]:
    """Имена осей, которые профиль заполняет, включая теги и ссылки."""
    names: list[str] = [level.axis for level in profile.depth]
    for extra in (profile.tags_axis, profile.links_axis):
        if extra is not None and extra not in names:
            names.append(extra)
    return tuple(names)


def uncovered_suffixes(profile: SourceProfile, suffixes: Iterable[str]) -> tuple[str, ...]:
    """Расширения, для которых профиль не задал `kind` явно."""
    known = {suffix.lower() for suffix in profile.kind_by_suffix}
    return tuple(sorted({suffix.lower() for suffix in suffixes} - known))
