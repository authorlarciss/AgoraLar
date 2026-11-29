"""Маршруты объектов: список, карточка, запись, удаление, patch, граф, ссылки."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any
from uuid import uuid4

from axislar_core.contracts import (
    Entity,
    EntityId,
    ErrorCode,
    Query,
    StorageQueryError,
    tombstone_entity,
)

from nu.gamma.public.http_helpers import (
    Response,
    _dump,
    _etag,
    _header,
    _int_param,
    _journal,
    _json,
    _parse_etag,
    _patches,
    _v1_error,
)
from nu.psi.contracts.beta import (
    JournalError,
    bulk_patch,
    entity_links,
    journaled_patch,
    list_objects,
    make_entry,
    subgraph,
    undo_last,
)
from nu.psi.contracts.iota import ParseError, parse_filter
from nu.psi.product import Product


class ObjectRoutes:
    """Часть `HttpApi`: маршруты модуля."""

    product: Product
    allow_origins: frozenset[str]

    async def _v1_objects(self, params: dict[str, list[str]]) -> Response:
        try:
            filters = tuple(parse_filter(token) for token in params.get("filter", []))
        except ParseError as error:
            return 400, _v1_error("invalid_filter", str(error))
        offset = _int_param(params, "offset", 0)
        limit = min(_int_param(params, "limit", 50), 200)
        if offset < 0 or limit <= 0:
            return 400, _v1_error("invalid_pagination", "offset >= 0 and 0 < limit <= 200")

        schema = await self.product.core.schema()
        for condition in filters:
            if schema.axis(condition.axis) is None and schema.scalar(condition.axis) is None:
                return 400, _v1_error(
                    "unknown_axis", f"axis {condition.axis!r} is not declared", axis=condition.axis
                )
        try:
            page = await list_objects(
                self.product.core.storage,
                Query(all=filters),
                offset=offset,
                limit=limit,
                title_scalar=params.get("title", ["title"])[0],
            )
        except StorageQueryError as error:
            return 422, _v1_error("invalid_query", str(error))
        return 200, {
            "objects": [{"id": row.id, "kind": row.kind, "title": row.title} for row in page.rows],
            "total": page.total,
            "offset": page.offset,
            "limit": page.limit,
        }

    async def _v1_object(self, entity_id: str, headers: Mapping[str, str] | None) -> Response:
        entity = await self.product.core.get(EntityId(entity_id))
        if entity is None:
            return 404, _v1_error("not_found", f"object {entity_id!r} not found")
        payload = entity.model_dump_json()
        etag = _etag(entity)
        presented = _header(headers, "If-None-Match")
        if presented == etag:
            return 304, {}, {"ETag": etag}
        return 200, {"entity": json.loads(payload)}, {"ETag": etag}

    async def _v1_create(self, body: bytes | None) -> Response:
        """Создать объект. `expected_rev=0` — «объекта быть не должно»."""
        try:
            payload = _json(body)
        except ValueError as error:
            return 400, _v1_error("invalid_body", str(error))
        payload.setdefault("id", uuid4().hex)
        try:
            entity = Entity.model_validate(payload)
        except ValueError as error:
            return 400, _v1_error("invalid_entity", str(error))
        errors = await self.product.core.storage.upsert(entity, expected_rev=0)
        if errors:
            if any(error.code is ErrorCode.CONFLICT for error in errors):
                return await self._conflict(str(entity.id))
            return 422, {"errors": [_dump(error) for error in errors]}
        saved = await self.product.core.get(entity.id)
        if saved is None:  # pragma: no cover - запись прошла, объект есть
            raise RuntimeError(f"object {entity.id!r} disappeared after write")
        _journal(self.product, make_entry("create", None, saved))
        return 201, {"id": str(saved.id), "rev": saved.rev}, {"ETag": _etag(saved)}

    async def _v1_delete(
        self,
        entity_id: str,
        headers: Mapping[str, str] | None,
    ) -> Response:
        """Удалить объект (tombstone) по политике ядра: отказ при живых ссылках."""
        expected, failure = await self._if_match(entity_id, headers)
        if failure is not None:
            return failure
        before = await self.product.core.get(EntityId(entity_id))
        errors = await tombstone_entity(
            self.product.core.storage, EntityId(entity_id), expected_rev=expected
        )
        if errors:
            if any(error.code is ErrorCode.REFERENCE_IN_USE for error in errors):
                return 409, {
                    "error": {
                        "code": "reference_in_use",
                        "message": errors[0].detail,
                        "axis": errors[0].axis,
                        "entity_id": entity_id,
                    }
                }
            if any(error.code is ErrorCode.CONFLICT for error in errors):
                return await self._conflict(entity_id)
            return 422, {"errors": [_dump(error) for error in errors]}
        # `get` не показывает tombstone, поэтому снимок «после» берём из
        # выборки с удалёнными: в журнале нужна ревизия, которую поставила
        # запись, иначе откат упрётся в CONFLICT.
        stored = await self.product.core.storage.list_entities(include_deleted=True)
        after = next((item for item in stored if str(item.id) == entity_id), None)
        _journal(self.product, make_entry("delete", before, after))
        return 200, {"deleted": entity_id}

    async def _v1_put_object(
        self,
        entity_id: str,
        body: bytes | None,
        headers: Mapping[str, str] | None,
    ) -> Response:
        """Записать объект; `If-Match` превращается в `expected_rev` (ADR-0021)."""
        try:
            payload = _json(body)
        except ValueError as error:
            return 400, _v1_error("invalid_body", str(error))
        payload["id"] = entity_id
        try:
            entity = Entity.model_validate(payload)
        except ValueError as error:
            return 400, _v1_error("invalid_entity", str(error), entity_id=entity_id)

        expected, failure = await self._if_match(entity_id, headers)
        if failure is not None:
            return failure

        errors = await self.product.core.storage.upsert(entity, expected_rev=expected)
        if errors:
            if any(error.code is ErrorCode.CONFLICT for error in errors):
                return await self._conflict(entity_id)
            return 422, {"errors": [_dump(error) for error in errors]}
        saved = await self.product.core.get(EntityId(entity_id))
        if saved is None:  # pragma: no cover - запись прошла, объект есть
            raise RuntimeError(f"object {entity_id!r} disappeared after write")
        etag = _etag(saved)
        return 200, {"id": str(saved.id), "rev": saved.rev}, {"ETag": etag}

    async def _v1_patch(self, body: bytes | None) -> Response:
        """Массовая правка фасетов: те же поля, что у `bulk_patch`."""
        try:
            payload = _json(body)
        except ValueError as error:
            return 400, _v1_error("invalid_body", str(error))

        try:
            patches = _patches(payload.get("ops"))
        except ValueError as error:
            return 400, _v1_error("invalid_ops", str(error))

        try:
            ids = await self._patch_targets(payload)
        except ValueError as error:
            return 400, _v1_error("invalid_target", str(error))
        if ids is None:
            return self._patch_route_error(payload)

        expected_raw = payload.get("expected_revs") or {}
        if not isinstance(expected_raw, dict):
            return 400, _v1_error("invalid_expected_revs", "expected_revs must be an object")
        expected: dict[str, int] = {}
        for key, value in expected_raw.items():
            if not isinstance(value, int):
                return 400, _v1_error(
                    "invalid_expected_revs", f"revision for {key!r} must be an integer"
                )
            expected[str(key)] = value

        force = bool(payload.get("force", False))
        storage = self.product.core.storage
        journal = self.product.journal
        if journal is None:
            result = await bulk_patch(
                storage, ids, patches, expected_revs=expected or None, force=force
            )
        else:
            result = await journaled_patch(
                storage,
                journal,
                ids,
                patches,
                expected_revs=expected or None,
                force=force,
            )
        return 200, {
            "changed": [{"id": key, "rev": rev} for key, rev in result.changed],
            "conflicts": list(result.conflicts),
            "skipped": [{"id": key, "axis": axis} for key, axis in result.skipped],
            "errors": [_dump(error) for error in result.errors],
        }

    def _patch_route_error(self, payload: dict[str, Any]) -> Response:
        """`ids` и `filter` взаимоисключающие, и один из них обязателен."""
        has_ids = payload.get("ids") is not None
        has_filter = payload.get("filter") is not None
        if has_ids and has_filter:
            return 400, _v1_error("invalid_target", "use either ids or filter, not both")
        return 400, _v1_error("invalid_target", "either ids or filter is required")

    async def _patch_targets(self, payload: dict[str, Any]) -> list[EntityId] | None:
        """Кого правим: список `id` или результат фильтра."""
        has_ids = payload.get("ids") is not None
        has_filter = payload.get("filter") is not None
        if has_ids == has_filter:
            return None
        if has_ids:
            raw_ids = payload["ids"]
            if not isinstance(raw_ids, list) or not raw_ids:
                raise ValueError("ids must be a non-empty list")
            return [EntityId(str(item)) for item in raw_ids]
        raw_filter = payload["filter"]
        if not isinstance(raw_filter, list):
            raise ValueError("filter must be a list of axis:op=value tokens")
        filters = tuple(parse_filter(str(token)) for token in raw_filter)
        schema = await self.product.core.schema()
        for condition in filters:
            if schema.axis(condition.axis) is None and schema.scalar(condition.axis) is None:
                raise ValueError(f"axis {condition.axis!r} is not declared")
        try:
            result = await self.product.core.query(Query(all=filters))
        except StorageQueryError as error:
            raise ValueError(str(error)) from error
        return [EntityId(item) for item in result.ids]

    async def _if_match(
        self,
        entity_id: str,
        headers: Mapping[str, str] | None,
    ) -> tuple[int | None, Response | None]:
        """`If-Match` → `expected_rev`. Второй элемент — готовый отказ."""
        raw = _header(headers, "If-Match")
        if raw is None:
            return None, None
        value = raw.strip()
        if value == "*":
            current = await self.product.core.get(EntityId(entity_id))
            if current is None:
                return None, (
                    404,
                    _v1_error("not_found", f"object {entity_id!r} not found", entity_id=entity_id),
                )
            return current.rev, None
        rev = _parse_etag(value)
        if rev is None:
            return None, (
                400,
                _v1_error(
                    "invalid_if_match",
                    f'expected ETag like "r3" or *, got {value!r}',
                    entity_id=entity_id,
                ),
            )
        return rev, None

    async def _conflict(self, entity_id: str) -> Response:
        """409 с текущим состоянием: редактор показывает «моё/чужое» (ADR-0021)."""
        current = await self.product.core.get(EntityId(entity_id))
        body: dict[str, Any] = _v1_error(
            "conflict",
            "object was changed by someone else",
            entity_id=entity_id,
        )
        if current is not None:
            body["current"] = {
                "etag": _etag(current),
                "entity": json.loads(current.model_dump_json()),
            }
        return 409, body

    async def _v1_links(self, entity_id: str, params: dict[str, list[str]]) -> Response:
        include_deleted = params.get("include_deleted", ["0"])[0] in {"1", "true", "yes"}
        rows = await entity_links(
            self.product.core.storage,
            EntityId(entity_id),
            include_deleted=include_deleted,
        )
        return 200, {
            "incoming": [
                {"axis": row.axis, "id": row.entity_id, "title": row.title}
                for row in rows
                if row.direction == "in"
            ],
            "outgoing": [
                {"axis": row.axis, "id": row.entity_id, "title": row.title}
                for row in rows
                if row.direction == "out"
            ],
        }

    async def _v1_graph(self, params: dict[str, list[str]]) -> Response:
        """Окно графа: `ids`, `depth`, `direction`, `axes`, `limit` (4.1)."""
        raw_ids = [item for token in params.get("ids", []) for item in token.split(",") if item]
        if not raw_ids:
            return 400, _v1_error("invalid_ids", "ids is required: /api/v1/graph?ids=a,b")
        try:
            depth = _int_param(params, "depth", 1)
            limit = min(_int_param(params, "limit", 200), 1000)
            axes = [axis for token in params.get("axes", []) for axis in token.split(",") if axis]
            window = await subgraph(
                self.product.core.storage,
                [EntityId(item) for item in raw_ids],
                depth=depth,
                axes=axes or None,
                direction=params.get("direction", ["both"])[0],
                limit=limit,
            )
        except ValueError as error:
            return 400, _v1_error("invalid_graph", str(error))
        return 200, {
            "nodes": [
                {"id": node.id, "label": node.label, "kind": node.kind, "ghost": node.ghost}
                for node in window.nodes
            ],
            "edges": [
                {
                    "source": edge.source,
                    "target": edge.target,
                    "axis": edge.axis,
                    "dangling": edge.dangling,
                }
                for edge in window.edges
            ],
            "truncated": window.truncated,
            "total": window.total,
        }

    async def _v1_undo(self) -> Response:
        """Откат последней журнальной правки (кнопка «отменить» в UI)."""
        journal = self.product.journal
        if journal is None:
            return 409, _v1_error("journal_unavailable", "у этого хранилища нет журнала (memory)")
        try:
            entry = await undo_last(self.product.core.storage, journal)
        except JournalError as error:
            return 409, _v1_error("journal_conflict", str(error))
        if entry is None:
            return 404, _v1_error("journal_empty", "откатывать нечего")
        return 200, {"undone": {"kind": entry.kind, "entity_id": entry.entity_id}}
