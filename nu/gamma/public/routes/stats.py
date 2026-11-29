"""Маршруты статистики разреженности."""

from __future__ import annotations

from nu.gamma.public.http_helpers import Response
from nu.psi.contracts.beta import store_stats
from nu.psi.product import Product


class StatsRoutes:
    """Часть `HttpApi`: маршруты модуля."""

    product: Product

    async def _v1_stats(self) -> Response:
        schema = await self.product.core.schema()
        entities = await self.product.core.storage.list_entities(include_deleted=True)
        artifacts = await self.product.core.storage.list_artifacts()
        stats = store_stats(self.product.store, schema, entities, artifacts)
        return 200, stats.as_dict()
