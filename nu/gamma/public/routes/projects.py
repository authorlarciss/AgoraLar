"""HTTP-маршруты реестра проектов для shell (ADR-0029)."""

from __future__ import annotations

from typing import Any

from nu.gamma.public.http_helpers import Response, _json, _v1_error
from nu.psi.contracts.beta import (
    ProjectRecord,
    ProjectRegistry,
    SourceRegistry,
    import_source,
)


def dump_project(record: ProjectRecord) -> dict[str, Any]:
    return {
        "id": record.id,
        "path": str(record.path) if record.path is not None else None,
        "name": record.name,
        "last_opened": record.last_opened,
        "kind": record.kind,
        "imported_from": record.imported_from,
        "source_id": record.source_id,
        "exists": record.exists,
        "data_dir": str(record.data_dir),
    }


class ProjectRoutes:
    """Часть `HttpApi`: реестр проектов (данные вне архива)."""

    def _registry(self) -> ProjectRegistry:
        return ProjectRegistry()

    def _v1_projects(self) -> Response:
        return 200, {"projects": [dump_project(item) for item in self._registry().list()]}

    def _v1_add_project(self, body: bytes | None) -> Response:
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
        try:
            record = self._registry().add(raw_path, name=name)
        except ValueError as error:
            return 422, _v1_error("invalid_project", str(error))
        return 201, dump_project(record)

    def _v1_project(self, project_id: str) -> Response:
        record = self._registry().get(project_id)
        if record is None:
            return 404, _v1_error("not_found", f"project {project_id!r} not found")
        return 200, dump_project(record)

    def _v1_touch_project(self, project_id: str) -> Response:
        record = self._registry().touch(project_id)
        if record is None:
            return 404, _v1_error("not_found", f"project {project_id!r} not found")
        return 200, dump_project(record)

    def _v1_relink_project(self, project_id: str, body: bytes | None) -> Response:
        try:
            payload = _json(body)
        except ValueError as error:
            return 400, _v1_error("invalid_body", str(error))
        raw_path = payload.get("path")
        if not isinstance(raw_path, str) or not raw_path:
            return 400, _v1_error("invalid_path", "path is required")
        try:
            record = self._registry().relink(project_id, raw_path)
        except ValueError as error:
            return 422, _v1_error("invalid_relink", str(error))
        return 200, dump_project(record)

    def _v1_import_project(self, body: bytes | None) -> Response:
        """Импортировать источник в новый внутренний проект (ADR-0046 §4).

        Только реестр и копия модели: серверу не нужен работающий продукт,
        чтобы завести проект — окно откроется следующим шагом.
        """
        try:
            payload = _json(body)
        except ValueError as error:
            return 400, _v1_error("invalid_body", str(error))
        source_id = payload.get("source_id")
        if not isinstance(source_id, str) or not source_id:
            return 400, _v1_error("invalid_source", "source_id is required")
        name = payload.get("name")
        if name is not None and not isinstance(name, str):
            return 400, _v1_error("invalid_name", "name must be a string")
        source = SourceRegistry().get(source_id)
        if source is None:
            return 404, _v1_error("not_found", f"source {source_id!r} not found")
        try:
            record = import_source(ProjectRegistry(), source, name=name)
        except ValueError as error:
            return 422, _v1_error("invalid_import", str(error))
        return 201, dump_project(record)

    def _v1_remove_project(self, project_id: str, params: dict[str, list[str]]) -> Response:
        delete_data = params.get("delete_data", ["false"])[0].lower() in {"1", "true", "yes"}
        try:
            record = self._registry().remove(project_id, delete_data=delete_data)
        except ValueError as error:
            return 404, _v1_error("not_found", str(error))
        return 200, {"removed": dump_project(record), "data_deleted": delete_data}
