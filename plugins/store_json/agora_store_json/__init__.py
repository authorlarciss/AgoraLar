"""JSON-хранилище для AxisLar: файл + эталонная семантика ядра.

Плагин продукта AgoraLar. Зависит только от `axislar-core`: манифест —
обычные данные (ADR-0013 продукта), DTO продукта не импортируются.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from io import BytesIO
from pathlib import Path
from typing import Any, BinaryIO

from axislar_core.contracts import (
    EMBEDDING_ROLE,
    Artifact,
    ArtifactRef,
    ArtifactWrite,
    AxisDefinition,
    Capability,
    DomainError,
    Entity,
    EntityId,
    ErrorCode,
    IReferenceIndex,
    ISimilarityIndex,
    IStorageEngine,
    Query,
    QueryResult,
    ReferenceLink,
    ScalarDefinition,
    SimilarHit,
    StorageSchema,
    build_core,
    cosine_similarity,
    decode_embedding,
    model_key,
    validate_artifact_capability,
)

#: Версия формата файла. Меняется при несовместимом изменении.
#: 3 — новые артефакты лежат файлами (`artifacts/<hash>`), в документе только
#: метаданные; 2 — артефакты пишутся base64url внутри документа; 1 — не было.
STORE_VERSION = 3

#: Версии, которые принимаем на чтение: 1 читается, только если в файле нет
#: артефактов (в 1 артефакты хранились как UTF-8 и бинарники ломались).
READABLE_VERSIONS = (1, 2, STORE_VERSION)

#: Размер куска при потоковой записи (ADR-0027 ядра).
STREAM_CHUNK = 1 << 20

#: Контракт ядра, с которым совместим плагин.
REQUIRES_CONTRACT = ">=7,<8"

#: Путь по умолчанию, если конфиг его не задал.
DEFAULT_PATH = Path(".agoralar") / "vault.json"


class JsonStoreError(RuntimeError):
    """Файл хранилища повреждён или несовместим по версии."""


class JsonStore(IStorageEngine, IReferenceIndex, ISimilarityIndex):
    """Хранилище в JSON-файле (ленивое открытие, атомарная перезапись).

    Формат файла — один документ целиком, поэтому любая запись переписывает
    файл: инкрементальной записи и индексов здесь нет, они есть только у
    `sqlite`-плагина. Для больших хранилищ это осознанно медленный бэкенд:
    JSON удобен переносимостью и диффами, а не скоростью.
    """

    def __init__(self, path: Path | str, schema: StorageSchema | None = None) -> None:
        self._path = Path(path)
        self._schema = schema
        self._engine: IStorageEngine | None = None
        #: Артефакты, чьи байты лежат файлами: хэш → метаданные.
        self._files: dict[str, ArtifactRef] = {}
        #: Артефакты старого формата: байты внутри документа (ленивое чтение).
        self._legacy: dict[str, ArtifactRef] = {}
        #: Возможности бэкенда не меняются в рантайме: считаем один раз.
        self._capabilities: frozenset[Capability] | None = None

    async def _store(self) -> IStorageEngine:
        if self._engine is None:
            self._engine = await self._load()
        return self._engine

    async def _load(self) -> IStorageEngine:
        if not self._path.is_file():
            engine = build_core().storage
            for axis in self._schema.axes if self._schema else ():
                await engine.add_axis(axis)
            for scalar in self._schema.scalars if self._schema else ():
                await engine.add_scalar(scalar)
            return engine

        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            raise JsonStoreError(f"broken JSON in {self._path}: {error}") from error

        if not isinstance(raw, dict) or raw.get("version") not in READABLE_VERSIONS:
            found = raw.get("version") if isinstance(raw, dict) else None
            raise JsonStoreError(
                f"unsupported store version in {self._path}: {found!r} (expected {STORE_VERSION})"
            )

        if raw["version"] == 1 and raw.get("artifacts"):
            raise JsonStoreError(
                f"store {self._path} is version 1 with artifacts: they were written as UTF-8 "
                "and binary data is unreliable; re-import them into a version 2 store"
            )

        try:
            schema = StorageSchema.model_validate(raw["schema"])
            artifacts = [dict(item) for item in raw.get("artifacts", [])]
            entities = [Entity.model_validate(item) for item in raw["entities"]]
        except (KeyError, TypeError, ValueError) as error:
            raise JsonStoreError(f"broken store {self._path}: {error}") from error

        engine = build_core().storage
        for axis in schema.axes:
            await engine.add_axis(axis)
        for scalar in schema.scalars:
            await engine.add_scalar(scalar)

        self._files = {}
        self._legacy = {}
        for item in artifacts:
            try:
                if "data" in item:
                    artifact = Artifact.model_validate(item)
                    artifact_errors = await engine.put_artifact(artifact)
                    if artifact_errors:
                        raise JsonStoreError(f"broken store {self._path}: {artifact_errors[0]}")
                    self._legacy[artifact.content_hash] = _ref(artifact)
                else:
                    reference = ArtifactRef.model_validate(item)
                    adopted = await engine.adopt_artifact(reference)
                    if adopted:
                        raise JsonStoreError(f"broken store {self._path}: {adopted[0]}")
                    self._files[reference.content_hash] = reference
            except (TypeError, ValueError) as error:
                raise JsonStoreError(f"broken store {self._path}: {error}") from error

        errors = await engine.bulk_upsert(entities)
        if errors:
            raise JsonStoreError(f"broken store {self._path}: {errors[0]}")
        return engine

    def _artifacts_dir(self) -> Path:
        """Каталог байтов рядом с документом: адрес — имя файла (ADR-0027)."""
        return self._path.parent / "artifacts"

    def _artifact_path(self, content_hash: str) -> Path:
        return self._artifacts_dir() / content_hash

    def _stored_media_type(self, content_hash: str) -> str | None:
        """Описание уже сохранённых байтов: файл или старый документ."""
        reference = self._files.get(content_hash) or self._legacy.get(content_hash)
        return None if reference is None else reference.media_type

    async def _flush(self) -> None:
        engine = await self._store()
        result = await engine.query(Query())
        entities = await engine.fetch_many(result.ids)
        artifacts: list[dict[str, Any]] = [
            json.loads(reference.model_dump_json()) for _, reference in sorted(self._files.items())
        ]
        for content_hash, _reference in sorted(self._legacy.items()):
            artifact = await engine.get_artifact(content_hash)
            if artifact is not None:
                artifacts.append(json.loads(artifact.model_dump_json()))
        payload = {
            "version": STORE_VERSION,
            "schema": json.loads((await engine.get_schema()).model_dump_json()),
            "artifacts": artifacts,
            "entities": [json.loads(entity.model_dump_json()) for entity in entities],
        }
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._path.with_suffix(f"{self._path.suffix}.tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(self._path)

    async def get_schema(self) -> StorageSchema:
        return await (await self._store()).get_schema()

    async def add_axis(self, axis: AxisDefinition) -> list[DomainError]:
        errors = await (await self._store()).add_axis(axis)
        if not errors:
            await self._flush()
        return errors

    async def add_scalar(self, scalar: ScalarDefinition) -> list[DomainError]:
        errors = await (await self._store()).add_scalar(scalar)
        if not errors:
            await self._flush()
        return errors

    async def upsert(self, entity: Entity, *, expected_rev: int | None = None) -> list[DomainError]:
        errors = await (await self._store()).upsert(entity, expected_rev=expected_rev)
        if not errors:
            await self._flush()
        return errors

    async def bulk_upsert(self, entities: Sequence[Entity]) -> list[DomainError]:
        errors = await (await self._store()).bulk_upsert(entities)
        if len(errors) < len(entities):
            await self._flush()
        return errors

    async def get(self, entity_id: EntityId) -> Entity | None:
        return await (await self._store()).get(entity_id)

    async def fetch_many(self, ids: Sequence[EntityId]) -> tuple[Entity, ...]:
        return await (await self._store()).fetch_many(ids)

    async def count(self) -> int:
        return await (await self._store()).count()

    async def list_entities(self, include_deleted: bool = False) -> tuple[Entity, ...]:
        return await (await self._store()).list_entities(include_deleted=include_deleted)

    async def query(self, query: Query) -> QueryResult:
        return await (await self._store()).query(query)

    async def put_artifact(self, artifact: Artifact) -> list[DomainError]:
        """Готовые байты — та же файловая запись, что и поток (ADR-0027)."""
        written = await self.put_artifact_stream(
            BytesIO(artifact.data), artifact.media_type, size=artifact.size
        )
        return list(written.errors)

    async def adopt_artifact(self, reference: ArtifactRef) -> list[DomainError]:
        """Каталог без байтов: запись в документе, файла может не быть (ADR-0028)."""
        errors = validate_artifact_capability(self.capabilities())
        if errors:
            return errors
        engine = await self._store()
        stored_type = self._stored_media_type(reference.content_hash)
        if stored_type is not None and stored_type != reference.media_type:
            return [
                DomainError(
                    code=ErrorCode.ARTIFACT_MISMATCH,
                    detail=(
                        f"artifact {reference.content_hash!r} is already stored as "
                        f"{stored_type!r}, not {reference.media_type!r}"
                    ),
                )
            ]
        if reference.content_hash not in self._legacy:
            self._files[reference.content_hash] = reference
            adopted = await engine.adopt_artifact(reference)
            if adopted:
                return adopted
            await self._flush()
        return []

    async def put_artifact_stream(
        self,
        stream: BinaryIO,
        media_type: str,
        *,
        size: int | None = None,
    ) -> ArtifactWrite:
        """Записать поток файлом; в документе остаются только метаданные."""
        errors = validate_artifact_capability(self.capabilities())
        if errors:
            return ArtifactWrite.failed(*errors)
        engine = await self._store()

        directory = self._artifacts_dir()
        directory.mkdir(parents=True, exist_ok=True)
        temporary = directory / f".incoming-{id(stream):x}"
        digest = hashlib.sha256()
        total = 0
        try:
            with temporary.open("wb") as target:
                while chunk := stream.read(STREAM_CHUNK):
                    digest.update(chunk)
                    total += len(chunk)
                    target.write(chunk)
        except OSError as error:  # pragma: no cover - диск/права
            temporary.unlink(missing_ok=True)
            raise JsonStoreError(f"cannot write artifact in {directory}: {error}") from error

        if size is not None and size != total:
            temporary.unlink(missing_ok=True)
            return ArtifactWrite.failed(
                DomainError(
                    code=ErrorCode.ARTIFACT_SIZE_MISMATCH,
                    detail=f"artifact stream is {total} bytes, expected {size}",
                )
            )

        content_hash = digest.hexdigest()
        stored_type = self._stored_media_type(content_hash)
        if content_hash in self._legacy:
            # Старый артефакт остаётся в документе: ленивая миграция (ADR-0027).
            temporary.unlink(missing_ok=True)
            legacy = self._legacy[content_hash]
            if legacy.media_type != media_type:
                return ArtifactWrite.failed(
                    DomainError(
                        code=ErrorCode.ARTIFACT_MISMATCH,
                        detail=(
                            f"artifact {content_hash!r} is already stored as "
                            f"{legacy.media_type!r}, not {media_type!r}"
                        ),
                    )
                )
            return ArtifactWrite.stored(legacy)
        if stored_type is not None and stored_type != media_type:
            temporary.unlink(missing_ok=True)
            return ArtifactWrite.failed(
                DomainError(
                    code=ErrorCode.ARTIFACT_MISMATCH,
                    detail=(
                        f"artifact {content_hash!r} is already stored as "
                        f"{stored_type!r}, not {media_type!r}"
                    ),
                )
            )

        final = self._artifact_path(content_hash)
        if final.exists():
            temporary.unlink(missing_ok=True)
        else:
            temporary.replace(final)
        reference = ArtifactRef(content_hash=content_hash, media_type=media_type, size=total)
        self._files[content_hash] = reference
        # Внутренний движок проверяет ссылки по своему каталогу: без этой
        # записи свежий артефакт выглядел бы висячим (ADR-0028).
        adopted = await engine.adopt_artifact(reference)
        if adopted:  # pragma: no cover - media_type уже сверен выше
            return ArtifactWrite.failed(*adopted)
        await self._flush()
        return ArtifactWrite.stored(reference)

    async def open_artifact(self, content_hash: str) -> BinaryIO | None:
        """Поток байтов: файл, а для старых записей — байты из документа."""
        await self._store()
        if content_hash in self._files:
            path = self._artifact_path(content_hash)
            return path.open("rb") if path.is_file() else None
        if content_hash in self._legacy:
            return await (await self._store()).open_artifact(content_hash)
        return None

    async def get_artifact(self, content_hash: str) -> Artifact | None:
        """Байты целиком — удобная обёртка; большие файлы читаются `open_artifact`."""
        await self._store()
        if content_hash in self._files:
            reference = self._files[content_hash]
            path = self._artifact_path(content_hash)
            if not path.is_file():
                return None
            return Artifact(
                content_hash=content_hash,
                media_type=reference.media_type,
                data=path.read_bytes(),
            )
        return await (await self._store()).get_artifact(content_hash)

    async def list_artifacts(self) -> tuple[ArtifactRef, ...]:
        await self._store()
        merged = {**self._legacy, **self._files}
        return tuple(merged[key] for key in sorted(merged))

    async def delete_artifact(self, content_hash: str) -> list[DomainError]:
        """Удалить, если никто не ссылается; файл и запись уходят вместе."""
        await self._store()
        if content_hash not in self._files:
            errors = await (await self._store()).delete_artifact(content_hash)
            if not errors:
                self._legacy.pop(content_hash, None)
                await self._flush()
            return errors

        engine = await self._store()
        users = sorted(
            str(entity.id)
            for entity in await engine.list_entities(include_deleted=True)
            if content_hash in {ref.content_hash for ref in entity.artifacts.values()}
        )
        if users:
            return [
                DomainError(
                    code=ErrorCode.ARTIFACT_IN_USE,
                    detail=(
                        f"artifact {content_hash!r} is referenced by "
                        f"{', '.join(users)}; remove the references first"
                    ),
                    entity_id=EntityId(users[0]),
                )
            ]
        self._files.pop(content_hash, None)
        self._artifact_path(content_hash).unlink(missing_ok=True)
        # Принятый в память каталог тоже чистим, иначе до перезапуска он
        # считался бы существующим для проверки ссылок.
        await engine.delete_artifact(content_hash)
        await self._flush()
        return []

    # -------------------------------------------------------------- близость

    async def _candidate_bytes(self, content_hash: str) -> bytes | None:
        """Байты артефакта: файл (ADR-0027) или старый документ."""
        if content_hash in self._files:
            path = self._artifact_path(content_hash)
            return path.read_bytes() if path.is_file() else None
        artifact = await (await self._store()).get_artifact(content_hash)
        return None if artifact is None else artifact.data

    async def similar_to(
        self,
        vector: Sequence[float],
        *,
        model: str,
        k: int = 10,
        min_score: float | None = None,
        where: Query | None = None,
    ) -> tuple[SimilarHit, ...]:
        """Перебор по объектам с эмбеддингом; фильтр `where` до сравнения."""
        if k < 1:
            raise ValueError("k must be at least 1")
        engine = await self._store()
        allowed: set[EntityId] | None = None
        if where is not None:
            filtered = await engine.query(where.model_copy(update={"limit": None, "offset": 0}))
            allowed = set(filtered.ids)

        hits: list[SimilarHit] = []
        for entity in await engine.list_entities():
            if allowed is not None and entity.id not in allowed:
                continue
            reference = entity.artifacts.get(EMBEDDING_ROLE)
            if reference is None or model_key(reference.derived_by) != model:
                continue
            data = await self._candidate_bytes(reference.content_hash)
            if data is None:
                continue
            score = cosine_similarity(vector, decode_embedding(data))
            if min_score is not None and score < min_score:
                continue
            hits.append(SimilarHit(id=entity.id, score=score))

        hits.sort(key=lambda hit: (-hit.score, str(hit.id)))
        return tuple(hits[:k])

    async def references_to(
        self,
        entity_id: EntityId,
        axes: Sequence[str] | None = None,
        *,
        include_deleted: bool = False,
    ) -> tuple[ReferenceLink, ...]:
        """Входящие ссылки: обход делегируется обратному индексу ядра (ADR-0021).

        Стор не ведёт второго индекса: записи и чтения идут через эталонный
        движок, поэтому «кто на меня ссылается» — это его индекс, а не
        копия в файле. SQL-пушдаун обхода появится вместе с пушдауном
        запросов (отдельный ADR).
        """
        engine = await self._store()
        if not isinstance(engine, IReferenceIndex):  # pragma: no cover - ядро умеет всегда
            return ()
        return await engine.references_to(entity_id, axes, include_deleted=include_deleted)

    def capabilities(self) -> frozenset[Capability]:
        if self._capabilities is None:
            self._capabilities = build_core().storage.capabilities()
        return self._capabilities


def _ref(artifact: Artifact) -> ArtifactRef:
    """Метаданные артефакта без байтов."""
    return ArtifactRef(
        content_hash=artifact.content_hash, media_type=artifact.media_type, size=artifact.size
    )


def create(options: Mapping[str, Any]) -> IStorageEngine:
    """Фабрика: путь из настроек плагина или значение по умолчанию."""
    raw_path = options.get("path")
    return JsonStore(Path(str(raw_path)) if raw_path else DEFAULT_PATH)


def plugin() -> dict[str, Any]:
    """Манифест плагина обычными данными (без DTO продукта)."""
    return {"requires_contract": REQUIRES_CONTRACT, "factory": create}


__all__ = [
    "DEFAULT_PATH",
    "REQUIRES_CONTRACT",
    "STORE_VERSION",
    "STREAM_CHUNK",
    "JsonStore",
    "JsonStoreError",
    "create",
    "plugin",
]
