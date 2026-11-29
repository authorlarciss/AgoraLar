"""Похожие объекты: разрешение источника в вектор и вызов порта (6.3).

Близость — не запрос: `Query` фильтрует, а скор считает порт
`ISimilarityIndex` (ADR-0023/0029 ядра). Здесь только продуктовый сценарий:
взять эмбеддинг объекта, проверить, что бэкенд умеет близость, и убрать
сам источник из выдачи.
"""

from __future__ import annotations

from axislar_core.contracts import (
    EMBEDDING_MEDIA_TYPE,
    EMBEDDING_ROLE,
    EntityId,
    ISimilarityIndex,
    IStorageEngine,
    Query,
    SimilarHit,
    decode_embedding,
    model_key,
)

from nu.beta.public.analyzers import IAnalyzer


class SimilarityUnavailableError(RuntimeError):
    """Близость невозможна: нет порта, эмбеддинга или его байтов."""


async def similar_entity(
    storage: IStorageEngine,
    entity_id: EntityId,
    *,
    k: int = 10,
    min_score: float | None = None,
    where: Query | None = None,
) -> tuple[SimilarHit, ...]:
    """Похожие на объект в пространстве его модели; источник исключён."""
    if not isinstance(storage, ISimilarityIndex):
        raise SimilarityUnavailableError(
            "хранилище не умеет близость (нет Capability.SIMILARITY_SEARCH) — "
            "нужен бэкенд с портом ISimilarityIndex"
        )
    entity = await storage.get(entity_id)
    if entity is None:
        raise SimilarityUnavailableError(f"объект {entity_id!r} не найден")

    reference = entity.artifacts.get(EMBEDDING_ROLE)
    if reference is None:
        raise SimilarityUnavailableError(f"у объекта {entity_id!r} нет артефакта роли embedding")
    model = model_key(reference.derived_by)
    if model is None:
        raise SimilarityUnavailableError(
            f"эмбеддинг объекта {entity_id!r} без derived_by: модель неизвестна"
        )

    artifact = await storage.get_artifact(reference.content_hash)
    if artifact is None:
        raise SimilarityUnavailableError(f"байты эмбеддинга {reference.content_hash!r} отсутствуют")
    vector = decode_embedding(artifact.data)

    # k+1: сам источник почти наверняка в выдаче, а вернуть нужно k соседей.
    hits = await storage.similar_to(vector, model=model, k=k + 1, min_score=min_score, where=where)
    return tuple(hit for hit in hits if hit.id != entity_id)[:k]


__all__ = ["SimilarityUnavailableError", "similar_entity", "similar_text"]


async def similar_text(
    storage: IStorageEngine,
    analyzer_name: str,
    analyzer: IAnalyzer,
    text: str,
    *,
    k: int = 10,
    min_score: float | None = None,
    where: Query | None = None,
) -> tuple[SimilarHit, ...]:
    """Похожие на текст: вектор считает плагин-анализатор, не ядро и не CLI."""
    if not isinstance(storage, ISimilarityIndex):
        raise SimilarityUnavailableError(
            "хранилище не умеет близость (нет Capability.SIMILARITY_SEARCH)"
        )
    if not analyzer.accepts("text/plain"):
        raise SimilarityUnavailableError(
            f"анализатор {analyzer_name!r} не принимает текст: {analyzer.describe()}"
        )

    role, data, media_type = analyzer.analyze(text.encode("utf-8"), "text/plain")
    if role != EMBEDDING_ROLE or media_type != EMBEDDING_MEDIA_TYPE:
        raise SimilarityUnavailableError(
            f"анализатор {analyzer_name!r} не эмбеддер: роль {role!r}, тип {media_type!r}"
        )
    vector = decode_embedding(data)
    if not any(vector):
        raise SimilarityUnavailableError("в тексте нет слов: вектор пуст, сравнивать нечего")

    model = f"{analyzer_name}@{analyzer.version}"
    return await storage.similar_to(vector, model=model, k=k, min_score=min_score, where=where)
