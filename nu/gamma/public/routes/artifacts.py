"""Маршруты артефактов: список, загрузка, байты потоком, анализ."""

from __future__ import annotations

import base64
import binascii
from datetime import UTC, datetime
from typing import Any

from axislar_core.contracts import EntityId, make_artifact

from nu.gamma.public.http_helpers import (
    Response,
    _dump,
    _json,
    _stream_chunks,
    _v1_error,
)
from nu.psi.contracts.beta import AnalyzeWriteError, IAnalyzer, UnknownPluginError, analyze_entity
from nu.psi.product import Product


class ArtifactRoutes:
    """Артефакты: часть `HttpApi`, вынесенная в миксин."""

    product: Product

    async def _list_artifacts(self) -> Response:
        references = await self.product.core.list_artifacts()
        return 200, {
            "artifacts": [
                {
                    "content_hash": reference.content_hash,
                    "media_type": reference.media_type,
                    "size": reference.size,
                }
                for reference in references
            ]
        }

    async def _put_artifact(self, body: bytes | None) -> Response:
        payload = _json(body)
        media_type = payload.get("media_type")
        encoded = payload.get("data")
        if not isinstance(media_type, str) or not media_type:
            return 400, {"error": "media_type is required"}
        if not isinstance(encoded, str):
            return 400, {"error": "data must be a base64 string"}
        try:
            data = base64.b64decode(encoded, validate=True)
            artifact = make_artifact(data, media_type)
        except (binascii.Error, ValueError) as error:
            return 400, {"error": f"invalid artifact: {error}"}

        errors = await self.product.core.put_artifact(artifact)
        if errors:
            return 422, {"errors": [_dump(error) for error in errors]}
        return 201, {
            "content_hash": artifact.content_hash,
            "media_type": artifact.media_type,
            "size": artifact.size,
        }

    async def _v1_put_artifact(self, body: bytes | None) -> Response:
        """Загрузка байтов в v1: тело `{media_type, data(base64)}`."""
        try:
            result = await self._put_artifact(body)
        except ValueError as error:
            return 400, _v1_error("invalid_body", str(error))
        status, payload = result[0], result[1]
        if status != 201 or not isinstance(payload, dict):
            return result
        return 201, {
            "content_hash": payload["content_hash"],
            "media_type": payload["media_type"],
            "size": payload["size"],
        }

    async def _get_artifact(self, content_hash: str) -> Response:
        artifact = await self.product.core.get_artifact(content_hash)
        if artifact is None:
            return 404, {"error": f"artifact {content_hash!r} not found"}
        return 200, {
            "artifact": {
                "content_hash": artifact.content_hash,
                "media_type": artifact.media_type,
                "size": artifact.size,
                "data": base64.b64encode(artifact.data).decode("ascii"),
            }
        }

    async def _stream_artifact(self, content_hash: str) -> Response:
        """Байты артефакта потоком, без base64 и без загрузки в память (6.5)."""
        metadata = {item.content_hash: item for item in await self.product.core.list_artifacts()}
        reference = metadata.get(content_hash)
        if reference is None:
            return 404, _v1_error("not_found", f"artifact {content_hash!r} not found")
        stream = await self.product.core.open_artifact(content_hash)
        if stream is None:  # принят без байтов (ADR-0028)
            return 404, _v1_error("not_found", f"artifact {content_hash!r} has no bytes")
        return (
            200,
            _stream_chunks(stream),
            {
                "Content-Type": reference.media_type,
                "Content-Length": str(reference.size),
                "Cache-Control": "no-store",
            },
        )

    async def _v1_analyze_object(self, entity_id: str, body: bytes | None) -> Response:
        """Прогнать анализатор по одному объекту и записать производный артефакт."""
        payload = _json(body)
        name = payload.get("analyzer")
        input_role = payload.get("input_role")
        if not isinstance(name, str) or not name:
            return 400, _v1_error("invalid_body", "analyzer is required")
        if not isinstance(input_role, str) or not input_role:
            return 400, _v1_error("invalid_body", "input_role is required")
        output_role = payload.get("output_role")
        if output_role is not None and not isinstance(output_role, str):
            return 400, _v1_error("invalid_body", "output_role must be a string")

        try:
            analyzer = self.product.registry.create(name, self.product.plugins.get(name, {}))
        except UnknownPluginError as error:
            return 404, _v1_error("unknown_plugin", str(error))
        if not isinstance(analyzer, IAnalyzer):
            return 400, _v1_error("not_analyzer", f"plugin {name!r} is not an analyzer")

        try:
            result = await analyze_entity(
                self.product.core.storage,
                EntityId(entity_id),
                analyzer,
                plugin_name=name,
                input_role=input_role,
                output_role=output_role,
                force=bool(payload.get("force", False)),
                at=datetime.now(UTC),
            )
        except AnalyzeWriteError as error:
            return 422, {"errors": [_dump(item) for item in error.errors]}
        except ValueError as error:
            return 422, _v1_error("analyze_failed", str(error))

        response: dict[str, Any] = {"status": result.status.value}
        if result.artifact is not None:
            response.update(
                {
                    "content_hash": result.artifact.content_hash,
                    "media_type": result.artifact.media_type,
                    "size": result.artifact.size,
                    "role": result.role,
                }
            )
        return 200, response

    async def _delete_artifact(self, content_hash: str) -> Response:
        errors = await self.product.core.delete_artifact(content_hash)
        if errors:
            return 409, {"errors": [_dump(error) for error in errors]}
        return 200, {"deleted": content_hash}
