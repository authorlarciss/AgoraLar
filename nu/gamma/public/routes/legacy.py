"""Старые маршруты API (до v1): схема, объект, запрос — оставлены для совместимости."""

from __future__ import annotations

import json

from axislar_core.contracts import AxisDefinition, Entity, EntityId, Query, ScalarDefinition

from nu.gamma.public.http_helpers import Response, _dump, _json
from nu.psi.product import Product


class LegacyRoutes:
    """Часть `HttpApi`: маршруты модуля."""

    product: Product
    token: str | None

    async def _add_axis(self, body: bytes | None) -> Response:
        try:
            axis = AxisDefinition.model_validate(_json(body))
        except ValueError as error:
            return 400, {"error": f"invalid axis: {error}"}

        errors = await self.product.core.add_axis(axis)
        if errors:
            return 422, {"errors": [_dump(error) for error in errors]}
        return 201, {"axis": _dump(axis)}

    async def _add_scalar(self, body: bytes | None) -> Response:
        try:
            scalar = ScalarDefinition.model_validate(_json(body))
        except ValueError as error:
            return 400, {"error": f"invalid scalar: {error}"}

        errors = await self.product.core.add_scalar(scalar)
        if errors:
            return 422, {"errors": [_dump(error) for error in errors]}
        return 201, {"scalar": _dump(scalar)}

    async def _get_entity(self, entity_id: str) -> Response:
        entity = await self.product.core.get(EntityId(entity_id))
        if entity is None:
            return 404, {"error": f"object {entity_id!r} not found"}
        return 200, {"entity": json.loads(entity.model_dump_json())}

    async def _put_entity(self, entity_id: str, body: bytes | None) -> Response:
        payload = _json(body)
        payload["id"] = entity_id
        try:
            entity = Entity.model_validate(payload)
        except ValueError as error:
            return 400, {"error": f"invalid entity: {error}"}

        errors = await self.product.core.upsert(entity)
        if errors:
            return 422, {"errors": [_dump(error) for error in errors]}
        return 201, {"id": str(entity.id)}

    async def _query(self, body: bytes | None) -> Response:
        try:
            query = Query.model_validate(_json(body))
        except ValueError as error:
            return 400, {"error": f"invalid query: {error}"}

        try:
            result = await self.product.core.query(query)
        except RuntimeError as error:  # плагины бэкендов
            return 422, {"error": str(error)}
        return 200, json.loads(result.model_dump_json())
