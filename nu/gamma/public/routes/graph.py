"""Граф и ETag/конфликты карточки объекта."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from axislar_core.contracts import EntityId

from nu.gamma.public.http_helpers import (
    Response,
    _etag,
    _header,
    _int_param,
    _parse_etag,
    _v1_error,
)
from nu.psi.contracts.beta import subgraph
from nu.psi.product import Product


class GraphRoutes:
    """Часть `HttpApi`: граф окрестности и условные запросы."""

    product: Product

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
