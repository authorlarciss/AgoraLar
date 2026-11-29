"""Анализ одного объекта: анализатор → производный артефакт (6.5).

Логика вынесена из CLI, чтобы её использовали и HTTP, и тесты: одна и та же
последовательность «взять входную роль, проверить тип, посчитать, записать
артефакт и ссылку с провенансом». Ядро не знает про анализаторы — здесь
только продуктовый сценарий.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from axislar_core.contracts import (
    Artifact,
    ArtifactRef,
    DomainError,
    EntityId,
    IStorageEngine,
    Provenance,
    make_artifact,
)

from nu.beta.public.analyzers import IAnalyzer


class AnalyzeStatus(StrEnum):
    """Почему объект не изменился (или изменился)."""

    ANALYZED = "analyzed"
    UP_TO_DATE = "up_to_date"
    WRONG_TYPE = "wrong_type"
    MISSING_INPUT = "missing_input"
    MISSING_ARTIFACT = "missing_artifact"


@dataclass(frozen=True, slots=True)
class AnalyzeResult:
    """Итог анализа одного объекта."""

    entity_id: EntityId
    status: AnalyzeStatus
    artifact: Artifact | None = None
    role: str | None = None


async def analyze_entity(
    storage: IStorageEngine,
    entity_id: EntityId,
    analyzer: IAnalyzer,
    *,
    plugin_name: str,
    input_role: str,
    output_role: str | None = None,
    force: bool = False,
    apply: bool = True,
    at: datetime | None = None,
) -> AnalyzeResult:
    """Проанализировать объект; `apply=False` — только посчитать.

    `plugin_name` попадает в `Provenance.plugin`: это имя плагина, а не
    версия модели. `output_role` — подсказка «готовую роль не пересчитывать»:
    если роль уже есть и `force` не задан, объект считается актуальным.
    """
    entity = await storage.get(entity_id)
    if entity is None:
        return AnalyzeResult(entity_id=entity_id, status=AnalyzeStatus.MISSING_INPUT)

    reference = entity.artifacts.get(input_role)
    if reference is None:
        return AnalyzeResult(entity_id=entity_id, status=AnalyzeStatus.MISSING_INPUT)
    if output_role and output_role in entity.artifacts and not force:
        return AnalyzeResult(entity_id=entity_id, status=AnalyzeStatus.UP_TO_DATE)

    artifact = await storage.get_artifact(reference.content_hash)
    if artifact is None:
        return AnalyzeResult(entity_id=entity_id, status=AnalyzeStatus.MISSING_ARTIFACT)
    if not analyzer.accepts(artifact.media_type):
        return AnalyzeResult(entity_id=entity_id, status=AnalyzeStatus.WRONG_TYPE)

    role, data, media_type = analyzer.analyze(artifact.data, artifact.media_type)
    if (
        not isinstance(role, str)
        or not role
        or not isinstance(data, bytes)
        or not isinstance(media_type, str)
        or not media_type
    ):
        raise ValueError(f"analyzer {plugin_name!r} returned an invalid result")
    if role in entity.artifacts and not force:
        return AnalyzeResult(entity_id=entity_id, status=AnalyzeStatus.UP_TO_DATE)

    derived = make_artifact(data, media_type)
    if not apply:
        return AnalyzeResult(
            entity_id=entity_id, status=AnalyzeStatus.ANALYZED, artifact=derived, role=role
        )

    errors = await storage.put_artifact(derived)
    if errors:
        raise AnalyzeWriteError(errors)
    provenance = Provenance(
        plugin=plugin_name,
        version=analyzer.version,
        at=at if at is not None else datetime.now(UTC),
    )
    updated = entity.model_copy(
        update={
            "artifacts": {
                **entity.artifacts,
                role: ArtifactRef(
                    content_hash=derived.content_hash,
                    media_type=derived.media_type,
                    size=derived.size,
                    derived_by=provenance,
                ),
            }
        }
    )
    errors = await storage.upsert(updated)
    if errors:
        raise AnalyzeWriteError(errors)
    return AnalyzeResult(
        entity_id=entity_id, status=AnalyzeStatus.ANALYZED, artifact=derived, role=role
    )


class AnalyzeWriteError(RuntimeError):
    """Запись артефакта или ссылки не прошла доменную проверку."""

    def __init__(self, errors: list[DomainError]) -> None:
        self.errors = tuple(errors)
        super().__init__("; ".join(str(error) for error in self.errors))


__all__ = [
    "AnalyzeResult",
    "AnalyzeStatus",
    "AnalyzeWriteError",
    "analyze_entity",
]
