"""Профиль поверх источника: исключения, вид и оси по пути (ADR-0038/0039).

Обёртка не знает про плагины и не меняет их: она получает поток объектов от
любого `IEntitySource` и применяет к нему правила профиля. Поэтому профиль
работает и с `markdown`, и с `filesystem`, и со сторонним источником —
без перевыпуска плагинов.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from axislar_core.contracts import CategoricalValue, Entity, IEntitySource

from nu.beta.public.profiles import axes_for as profile_axes
from nu.beta.public.profiles import extra_facet as profile_extra
from nu.beta.public.profiles import select_zone as profile_zone
from nu.beta.public.profiles import zone_depth as profile_zone_depth
from nu.beta.public.profiles import zone_directories as profile_zone_dirs
from nu.beta.public.profiles import zone_excludes as profile_excludes
from nu.beta.public.profiles import zone_kind as profile_kind_for
from nu.psi.contracts.alpha import SourceProfile


@dataclass(frozen=True, slots=True)
class ImportReport:
    """Итог разбора источника под профилем: что взято, что отброшено и почему."""

    profile: str
    scanned: int = 0
    excluded: int = 0
    by_kind: Mapping[str, int] = field(default_factory=dict)
    extra: Mapping[str, int] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {
            "profile": self.profile,
            "scanned": self.scanned,
            "excluded": self.excluded,
            "by_kind": dict(self.by_kind),
            "extra": dict(self.extra),
            "warnings": list(self.warnings),
        }

    def summary(self) -> str:
        kinds = ", ".join(f"{kind}={count}" for kind, count in sorted(self.by_kind.items())) or "—"
        text = (
            f"profile {self.profile}: объектов {self.scanned}, исключено {self.excluded}, "
            f"виды: {kinds}, предупреждений {len(self.warnings)}"
        )
        if self.extra:
            extras = ", ".join(f"{axis}={count}" for axis, count in sorted(self.extra.items()))
            text += f", доп. оси: {extras}"
        return text


class ProfiledSource(IEntitySource):
    """Источник под профилем: фильтр `exclude`, `kind` по суффиксу, оси по уровням."""

    def __init__(self, inner: IEntitySource, profile: SourceProfile) -> None:
        self.inner = inner
        self.profile = profile
        self.warnings: list[str] = []
        self.report = ImportReport(profile=profile.name)

    def describe(self) -> str:
        return f"{self.inner.describe()} (профиль {self.profile.name})"

    @property
    def stripped(self) -> int:
        """Сколько названий изменила чистка кодов у источника."""
        return int(getattr(self.inner, "stripped", 0))

    @property
    def stripped_examples(self) -> list[str]:
        return list(getattr(self.inner, "stripped_examples", []))

    async def scan(self) -> AsyncIterator[Entity]:
        counts: Counter[str] = Counter()
        extras: Counter[str] = Counter()
        warnings: list[str] = []
        excluded = 0
        scanned = 0
        async for entity in self.inner.scan():
            relative = self._relative(entity)
            match = profile_zone(self.profile, relative.parent) if relative is not None else None
            zone, pattern = match if match is not None else (None, "")
            if relative is not None and profile_excludes(self.profile, zone, relative):
                excluded += 1
                continue
            scanned += 1
            kind = profile_kind_for(self.profile, zone, relative.suffix if relative else "")
            update: dict[str, object] = {}
            if kind != entity.kind:
                update["kind"] = kind
            directories = relative.parent.parts if relative is not None else ()
            inside = profile_zone_dirs(pattern, directories) if zone is not None else directories
            facets, level_warnings = profile_axes(
                self.profile,
                inside if inside is not None else (),
                where=relative.as_posix() if relative else entity.id,
                depth=profile_zone_depth(self.profile, zone),
            )
            warnings.extend(level_warnings)
            extra = profile_extra(self.profile, zone, directories, pattern=pattern)
            if extra is not None:
                facets[extra[0]] = (extra[1],)
                extras[extra[0]] += 1
            if facets:
                merged = dict(entity.facets)
                for axis, values in facets.items():
                    if axis not in merged:
                        merged[axis] = tuple(CategoricalValue(value=value) for value in values)
                update["facets"] = merged
            counts[kind] += 1
            yield entity.model_copy(update=update) if update else entity
        self.warnings = warnings
        self.report = ImportReport(
            profile=self.profile.name,
            scanned=scanned,
            excluded=excluded,
            by_kind=dict(counts),
            extra=dict(extras),
            warnings=tuple(warnings),
        )

    def _relative(self, entity: Entity) -> PurePosixPath | None:
        """Путь объекта относительно корня источника — из `origin.key`."""
        if entity.origin is None or not entity.origin.key:
            return None
        return PurePosixPath(entity.origin.key)
