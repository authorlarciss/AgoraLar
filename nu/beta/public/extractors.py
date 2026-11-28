"""Извлечение фактов из содержимого: `extractor` как вид плагина (6.1).

Анализатор производит **артефакт** (превью, эмбеддинг), экстрактор — **данные
модели**: измеримые и категориальные значения, которыми потом фильтруют.
Например, ffprobe даёт длительность и разрешение видео, и это становится
осями, а не строчкой в превью.

Плагин остаётся независимым: он получает байты и `media_type`, а возвращает
обычный словарь «имя → значение». Тип значения определяет схема хранилища, а
не плагин: `float`/`int` идут в измеримые оси, `str` — в категориальные,
скаляры объявлены отдельно продуктом.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol

from axislar_core.contracts import (
    ArtifactRef,
    CategoricalValue,
    DomainError,
    EntityId,
    FacetOwner,
    FacetValue,
    IStorageEngine,
    MeasurableValue,
    Provenance,
)


class IExtractor(Protocol):
    """Что обязан уметь плагин вида `extractor`."""

    @property
    def version(self) -> str:
        """Версия алгоритма — попадает в `derived_by`."""

    def describe(self) -> str:
        """Чем извлекает и какие оси даёт."""

    def accepts(self, media_type: str) -> bool:
        """Годится ли артефакт этому экстрактору."""

    def extract(self, data: bytes, media_type: str) -> Mapping[str, object]:
        """Факты: имя → значение (`str` — категория, `int`/`float` — число)."""


@dataclass(frozen=True, slots=True)
class ExtractResult:
    """Что удалось применить и что пропущено."""

    facts: dict[str, object] = field(default_factory=dict)
    applied: tuple[str, ...] = ()
    skipped: tuple[tuple[str, str], ...] = ()
    errors: tuple[DomainError, ...] = ()


def _value(axis_kind: str, raw: object) -> FacetValue | None:
    """Значение нужного типа по роду оси; `None` — несовместимо."""
    if axis_kind == "measurable":
        if isinstance(raw, bool) or not isinstance(raw, int | float):
            return None
        return MeasurableValue(value=float(raw))
    if isinstance(raw, str | bool):
        return CategoricalValue(value=str(raw))
    if isinstance(raw, int | float):
        return CategoricalValue(value=str(raw))
    return None


async def extract_facts(
    storage: IStorageEngine,
    entity_id: EntityId,
    extractor: IExtractor,
    *,
    plugin_name: str = "extractor",
    role: str | None = None,
    write: bool = True,
) -> ExtractResult:
    """Извлечь факты из артефакта объекта и записать их с `owners=analysis`.

    Артефакт выбирается по роли или первый, который экстрактор принимает.
    Значения пишутся одной записью с `expected_rev = текущая ревизия`: гонка
    с правкой даёт `CONFLICT`, а не потерю данных (ADR-0024 ядра).
    """
    entity = await storage.get(entity_id)
    if entity is None:
        raise ValueError(f"object {entity_id!r} not found")

    candidates = entity.artifacts
    if role is not None:
        candidates = {name: ref for name, ref in candidates.items() if name == role}
    chosen: tuple[str, ArtifactRef] | None = None
    for name, ref in candidates.items():
        if extractor.accepts(ref.media_type):
            chosen = (name, ref)
            break
    if chosen is None:
        raise ValueError(f"no artifact for {entity_id!r} accepted by {extractor.describe()}")

    artifact = await storage.get_artifact(chosen[1].content_hash)
    if artifact is None:
        raise ValueError(f"artifact {chosen[1].content_hash!r} is missing")
    facts = dict(extractor.extract(artifact.data, artifact.media_type))

    schema = await storage.get_schema()
    facets: dict[str, tuple[FacetValue, ...]] = {}
    scalars: dict[str, str] = {}
    applied: list[str] = []
    skipped: list[tuple[str, str]] = []
    for name, raw in facts.items():
        axis = schema.axis(name)
        if axis is not None:
            value = _value(axis.kind.value, raw)
            if value is None:
                skipped.append((name, f"значение {raw!r} не подходит для оси {axis.kind.value}"))
                continue
            facets[name] = (value,)
            applied.append(name)
            continue
        scalar = schema.scalar(name)
        if scalar is not None:
            scalars[name] = str(raw)
            applied.append(name)
            continue
        skipped.append((name, "нет такой оси или скаляра в схеме"))

    if not facets and not scalars:
        return ExtractResult(facts=facts, skipped=tuple(skipped))
    if not write:
        return ExtractResult(facts=facts, applied=tuple(applied), skipped=tuple(skipped))

    owners = dict(entity.owners)
    derived = dict(entity.derived_by)
    provenance = Provenance(plugin=plugin_name, version=extractor.version, at=datetime.now(UTC))
    for name in facets:
        owners[name] = FacetOwner.ANALYSIS
        derived[name] = provenance
    for name in scalars:
        derived[name] = provenance

    updated = entity.model_copy(
        update={
            "facets": {**entity.facets, **facets},
            "scalars": {**entity.scalars, **scalars},
            "owners": owners,
            "derived_by": derived,
        }
    )
    errors = await storage.upsert(updated, expected_rev=entity.rev)
    return ExtractResult(
        facts=facts,
        applied=tuple(applied),
        skipped=tuple(skipped),
        errors=tuple(errors),
    )


__all__ = ["ExtractResult", "IExtractor", "extract_facts"]
