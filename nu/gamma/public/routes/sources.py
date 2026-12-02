"""HTTP-маршруты реестра источников для shell (ADR-0046)."""

from __future__ import annotations

from typing import Any

from nu.gamma.public.http_helpers import Response, _json, _v1_error
from nu.psi.contracts.beta import SourceRecord, SourceRegistry


def dump_source(record: SourceRecord) -> dict[str, Any]:
    return {
        "id": record.id,
        "path": str(record.path),
        "name": record.name,
        "template": record.template,
        "last_scan": record.last_scan,
        "last_opened": record.last_opened,
        "exists": record.exists,
        "cache_dir": str(record.cache_dir),
    }


class SourceRoutes:
    """Часть `HttpApi`: внешние источники (папки, которые читаем)."""

    def _sources(self) -> SourceRegistry:
        return SourceRegistry()

    def _v1_folders(self) -> Response:
        return 200, {"sources": [dump_source(item) for item in self._sources().list()]}

    def _v1_add_folder(self, body: bytes | None) -> Response:
        try:
            payload = _json(body)
        except ValueError as error:
            return 400, _v1_error("invalid_body", str(error))
        raw_path = payload.get("path")
        if not isinstance(raw_path, str) or not raw_path:
            return 400, _v1_error("invalid_path", "path is required")
        name = payload.get("name")
        if name is not None and not isinstance(name, str):
            return 400, _v1_error("invalid_name", "name must be a string")
        template = payload.get("template")
        if template is not None and not isinstance(template, str):
            return 400, _v1_error("invalid_template", "template must be a string")
        try:
            record = self._sources().add(raw_path, name=name, template=template)
        except ValueError as error:
            return 422, _v1_error("invalid_source", str(error))
        return 201, dump_source(record)

    def _v1_folder(self, source_id: str) -> Response:
        record = self._sources().get(source_id)
        if record is None:
            return 404, _v1_error("not_found", f"source {source_id!r} not found")
        return 200, dump_source(record)

    def _v1_remove_folder(self, source_id: str, params: dict[str, list[str]]) -> Response:
        delete_cache = params.get("delete_cache", ["false"])[0].lower() in {"1", "true", "yes"}
        try:
            record = self._sources().remove(source_id, delete_cache=delete_cache)
        except ValueError as error:
            return 404, _v1_error("not_found", str(error))
        return 200, {"removed": dump_source(record), "cache_deleted": delete_cache}
