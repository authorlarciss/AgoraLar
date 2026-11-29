"""Профиль источника: правила разбора дерева (ADR-0038, ADR-0039).

Здесь только чистые правила: что исключить, какой `kind`, какие оси дают
уровни каталогов. Ни чтения файлов, ни записи: адаптер источника остаётся
ответственным за байты, профиль — за смысл.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import PurePosixPath

from nu.psi.contracts.alpha import DepthLevel, SourceProfile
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
) -> tuple[dict[str, tuple[str, ...]], list[str]]:
    """Значения осей по уровням каталогов и предупреждения о несоответствиях.

    Недостающие уровни — разреженность, это норма. Лишние уровни и сегмент,
    не подошедший под шаблон, попадают в предупреждения: объект всё равно
    импортируется (ADR-0016 — адаптер сообщает, а не решает молча).
    """
    facets: dict[str, tuple[str, ...]] = {}
    warnings: list[str] = []
    label = where or "/".join(directories) or "."
    for level, segment in zip(profile.depth, directories, strict=False):
        facets[level.axis] = (segment,)
        if level.glob != "*" and not PurePosixPath(segment).full_match(level.glob):
            warnings.append(
                f"{label}: сегмент {segment!r} не подходит под шаблон {level.glob!r} "
                f"оси {level.axis!r}"
            )
    if len(directories) > len(profile.depth):
        extra = "/".join(directories[len(profile.depth) :])
        warnings.append(
            f"{label}: дерево глубже профиля — {len(directories)} уровней против "
            f"{len(profile.depth)}; лишние уровни: {extra}"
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
