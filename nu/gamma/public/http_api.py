"""HTTP-интерфейс продукта: маршрутизация отдельно от транспорта.

Здесь нет доменной логики: разбор JSON → вызов контрактов ядра → JSON.
Транспорт (сокеты) живёт в `http_server.py`, поэтому маршруты тестируются
без сети.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import secrets
import threading
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

from axislar_core.contracts import (
    AxisDefinition,
    DomainError,
    Entity,
    EntityId,
    ErrorCode,
    IEntitySource,
    Query,
    ScalarDefinition,
    StorageQueryError,
    SyncPolicy,
    apply_plan,
    make_artifact,
    plan_sync,
    tombstone_entity,
)

from nu.gamma.public.api_contract import API_HEADER, API_VERSION, ENDPOINTS, accepts_api
from nu.psi.contracts.beta import (
    AnalyzeWriteError,
    FacetPatch,
    IAnalyzer,
    JournalError,
    UnknownPluginError,
    analyze_entity,
    apply_setup,
    bulk_patch,
    entity_links,
    journaled_patch,
    list_objects,
    list_projects,
    make_entry,
    preview_setup,
    setup_state,
    store_stats,
    subgraph,
    undo_last,
)
from nu.psi.contracts.iota import ParseError, parse_filter
from nu.psi.contracts.mu import CONTRACT_VERSION, KERNEL_CONTRACT_VERSION, __version__
from nu.psi.product import Product

_LOG = logging.getLogger("agoralar.http")

#: Методы, меняющие состояние: для них проверяется источник запроса.
MUTATING_METHODS = frozenset({"POST", "PUT", "DELETE", "PATCH"})

#: Имя сессионной cookie: `SameSite=Strict` — браузер не пришлёт её с чужой
#: страницы, поэтому подделанное значение = признак вмешательства.
SESSION_COOKIE = "agoralar_session"

#: Хосты, которые считаются «своими» для loopback-режима.
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]"})

#: (status, payload[, headers]) — ответ маршрута.
#: Тело ответа: JSON (dict) или поток байтов с заголовками (артефакты).
ArtifactBody = Iterable[bytes]
Response = (
    tuple[int, dict[str, Any]]
    | tuple[int, dict[str, Any], dict[str, str]]
    | tuple[int, ArtifactBody, dict[str, str]]
)


#: Путь, который остаётся открытым при включённом токене: пробы живости.
OPEN_PATH = "/health"

#: Каталог статики UI (лежит рядом с модулем, работает при любом имени пакета).
STATIC_DIR = Path(__file__).parent / "static"

#: Типы файлов статики; всё остальное не отдаётся.
STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".webp": "image/webp",
    ".woff2": "font/woff2",
}


class HttpApi:
    """Маршруты продукта поверх `Product`.

    `token=None` — режим «только локально»: проверок нет, и это допустимо
    лишь на loopback (ADR-0014, ADR-0017). С токеном каждый запрос, кроме
    `/health`, требует `Authorization: Bearer <token>`.
    """

    def __init__(
        self,
        product: Product,
        token: str | None = None,
        allow_origins: Sequence[str] = (),
        ui_dir: Path | None = None,
        ui_description: str = "builtin (deprecated fallback)",
    ) -> None:
        self.product = product
        self.token = token or None
        #: Внешний интерфейс (ADR-0023, S2): свой каталог сборки вместо
        #: встроенной статики. `None` — встроенный клиент.
        self.ui_dir = Path(ui_dir).resolve() if ui_dir is not None else None
        #: Что отдаётся клиенту: installed/fallback/directory (ADR-0023 S4).
        self.ui_description = ui_description
        #: Чужие origin'ы, которым разрешено ходить в API (ADR-0023 S2):
        #: внешний UI на другом порту. Пусто — только loopback.
        self.allow_origins = frozenset(item.rstrip("/") for item in allow_origins)
        #: Фоновые задачи синхронизации: id -> состояние (фаза 3.5).
        self._jobs: dict[str, dict[str, Any]] = {}
        self._jobs_lock = threading.Lock()
        #: Значение сессионной cookie для этого процесса (5.7).
        self.session = secrets.token_urlsafe(16)
        #: Автосинхронизация (5.6): поток-планировщик и отметка последнего успеха.
        self._autosync_thread: threading.Thread | None = None
        self._last_sync: dict[str, Any] | None = None

    async def handle(
        self,
        method: str,
        path: str,
        body: bytes | None,
        headers: Mapping[str, str] | None = None,
    ) -> Response:
        """Обработать один запрос."""
        route = path.split("?", 1)[0].rstrip("/") or "/"
        parts = [part for part in route.split("/") if part]

        if method == "OPTIONS" and (route == "/api/v1" or route.startswith("/api/v1/")):
            return self._preflight(headers)

        if method in MUTATING_METHODS:
            if not _same_origin(headers, self.allow_origins):
                return 403, {"error": "cross-origin request rejected"}
            presented = _cookie(headers, SESSION_COOKIE)
            if presented is not None and presented != self.session:
                return 403, {"error": "stale session cookie"}
            if presented is None and _browser_request(headers):
                # Браузер обязан принести нашу cookie: `SameSite=Strict` не даёт
                # чужой странице её отправить, поэтому отсутствие — отказ
                # (ADR-0020/0024). Локальные процессы cookie не получают и не
                # обязаны её иметь.
                return 403, {"error": "session cookie is required"}

        if self.token is not None and route != OPEN_PATH and not self._authorized(headers):
            return 401, {"error": "unauthorized"}

        if route == "/api/v1" or route.startswith("/api/v1/"):
            declared = _header(headers, API_HEADER)
            if declared is not None and not accepts_api(declared):
                return 400, _v1_error(
                    "incompatible_api",
                    f"клиент объявил API {declared!r}, сервер отдаёт v{API_VERSION}",
                    api_version=API_VERSION,
                )
            return await self._handle_v1(method, parts[2:], path.partition("?")[2], body, headers)

        if route == "/health" and method == "GET":
            return 200, {
                "product": __version__,
                "product_contract": CONTRACT_VERSION,
                "kernel_contract": KERNEL_CONTRACT_VERSION,
                "ui": self.ui_description,
                "store": self.product.store,
            }

        if route == "/schema" and method == "GET":
            schema = await self.product.core.schema()
            return 200, {"schema": _dump(schema)}

        if route == "/axes" and method == "POST":
            return await self._add_axis(body)

        if route == "/scalars" and method == "POST":
            return await self._add_scalar(body)

        if route == "/query" and method == "POST":
            return await self._query(body)

        if route == "/plugins" and method == "GET":
            return 200, {
                "available": [
                    {
                        "name": manifest.name,
                        "kind": manifest.kind.value,
                        "requires_contract": manifest.requires_contract,
                    }
                    for manifest in self.product.registry.available
                ],
                "rejected": [
                    {"name": item.name, "kind": item.kind, "reason": item.reason}
                    for item in self.product.registry.rejected
                ],
            }

        if route == "/artifacts":
            if method == "GET":
                return await self._list_artifacts()
            if method == "POST":
                return await self._put_artifact(body)

        if len(parts) == 2 and parts[0] == "artifacts":
            content_hash = parts[1]
            if method == "GET":
                return await self._get_artifact(content_hash)
            if method == "DELETE":
                return await self._delete_artifact(content_hash)

        if len(parts) == 2 and parts[0] == "objects":
            entity_id = parts[1]
            if method == "GET":
                return await self._get_entity(entity_id)
            if method == "PUT":
                return await self._put_entity(entity_id, body)

        if not _known(route, parts):
            return 404, {"error": "not found", "path": route}
        return 405, {"error": "method not allowed", "method": method, "path": route}

    # ------------------------------------------------------ статика UI

    def static_asset(self, path: str) -> tuple[bytes, str] | None:
        """Файл интерфейса по пути; `None` — не статика.

        Встроенный клиент отдаётся по белому списку имён: путь из запроса не
        участвует в сборке имени. Внешний UI (`--ui`) — целый каталог, поэтому
        путь проверяется на выход за его пределы.
        """
        route = path.split("?", 1)[0]
        if self.ui_dir is not None:
            return _external_asset(self.ui_dir, route)
        name = "index.html" if route in {"", "/"} else route.removeprefix("/static/")
        if route != "/" and not route.startswith("/static/"):
            return None
        if not name or "/" in name or name.startswith("."):
            return None
        target = STATIC_DIR / name
        if not target.is_file():
            return None
        content_type = STATIC_TYPES.get(target.suffix)
        if content_type is None:
            return None
        return target.read_bytes(), content_type

    # ------------------------------------------------------------- API v1

    def _preflight(self, headers: Mapping[str, str] | None) -> Response:
        """CORS-preflight для внешнего UI: разрешаем только известные origin'ы."""
        origin = _header(headers, "Origin") or ""
        if origin.rstrip("/") not in self.allow_origins:
            return 403, _v1_error("origin_not_allowed", f"origin {origin!r} is not allowed")
        return (
            204,
            {},
            {
                "Access-Control-Allow-Origin": origin,
                "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
                "Access-Control-Allow-Headers": "Content-Type, If-Match, Authorization, X-Agora-Api",
                "Access-Control-Max-Age": "600",
                "Vary": "Origin",
            },
        )

    async def _handle_v1(
        self,
        method: str,
        parts: list[str],
        query_text: str,
        body: bytes | None,
        headers: Mapping[str, str] | None,
    ) -> Response:
        """Версионированный API для клиентов (UI). Старые маршруты не трогаем."""
        params = parse_qs(query_text)
        if not parts:
            return 200, {
                "api": "v1",
                "api_version": API_VERSION,
                "endpoints": [
                    {"method": method, "path": path, "summary": summary}
                    for method, path, summary in ENDPOINTS
                ],
                "product": __version__,
                "product_contract": CONTRACT_VERSION,
                "kernel_contract": KERNEL_CONTRACT_VERSION,
            }
        head = parts[0]
        if head == "objects" and len(parts) == 1 and method == "GET":
            return await self._v1_objects(params)
        if head == "objects" and len(parts) == 1 and method == "POST":
            return await self._v1_create(body)
        if head == "objects" and len(parts) == 2 and method == "GET":
            return await self._v1_object(parts[1], headers)
        if head == "objects" and len(parts) == 2 and method == "DELETE":
            return await self._v1_delete(parts[1], headers)
        if head == "objects" and len(parts) == 2 and method == "PUT":
            return await self._v1_put_object(parts[1], body, headers)
        if head == "patch" and len(parts) == 1 and method == "POST":
            return await self._v1_patch(body)
        if head == "undo" and len(parts) == 1 and method == "POST":
            return await self._v1_undo()
        if head == "graph" and len(parts) == 1 and method == "GET":
            return await self._v1_graph(params)
        if head == "setup" and len(parts) == 1 and method == "GET":
            return self._v1_setup()
        if head == "setup" and len(parts) == 2 and parts[1] == "preview" and method == "POST":
            return await self._v1_setup_preview(body)
        if head == "setup" and len(parts) == 2 and parts[1] == "apply" and method == "POST":
            return await self._v1_setup_apply(body)
        if head == "status" and len(parts) == 1 and method == "GET":
            return self._v1_status()
        if head == "recent" and len(parts) == 1 and method == "GET":
            return self._v1_recent()
        if head == "sources" and len(parts) == 1 and method == "GET":
            return self._v1_sources()
        if head == "sync" and len(parts) == 1 and method == "POST":
            return self._v1_sync(body)
        if head == "jobs" and len(parts) == 2 and method == "GET":
            return self._v1_job(parts[1])
        if head == "jobs" and len(parts) == 3 and parts[2] == "cancel" and method == "POST":
            return self._v1_cancel(parts[1])
        if head == "objects" and len(parts) == 3 and parts[2] == "links" and method == "GET":
            return await self._v1_links(parts[1], params)
        if head == "stats" and len(parts) == 1 and method == "GET":
            return await self._v1_stats()
        if head == "artifacts" and len(parts) == 1 and method == "POST":
            return await self._v1_put_artifact(body)
        if head == "artifacts" and len(parts) == 2 and method == "GET":
            return await self._get_artifact(parts[1])
        if head == "artifacts" and len(parts) == 3 and parts[2] == "raw" and method == "GET":
            return await self._stream_artifact(parts[1])
        if head == "objects" and len(parts) == 3 and parts[2] == "analyze" and method == "POST":
            return await self._v1_analyze_object(parts[1], body)
        return 404, _v1_error("not_found", f"no v1 route {'/'.join(parts)}")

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

    def _v1_status(self) -> Response:
        """Состояние синхронизации для шапки UI (5.6)."""
        with self._jobs_lock:
            running = [job for job in self._jobs.values() if job["status"] == "running"]
            last = dict(self._last_sync) if self._last_sync else None
        return 200, {
            "sync": {
                "running": bool(running),
                "job": running[-1]["id"] if running else None,
                "last": last,
            },
            "ui": {"description": self.ui_description},
        }

    def start_autosync(self) -> None:
        """Запустить автосинхронизацию по конфигу `[sync]` (5.6).

        `on_open` — прогон сразу при старте, `interval` — период повторов
        (0 — только при открытии). Один поток на процесс; повторный вызов
        ничего не делает.
        """
        source = self.product.sync.get("source")
        if not isinstance(source, str) or not source or self._autosync_thread is not None:
            return
        raw_interval = self.product.sync.get("interval", 0)
        interval = raw_interval if isinstance(raw_interval, int) and raw_interval > 0 else 0
        on_open = self.product.sync.get("on_open", True) is not False

        def loop() -> None:
            if on_open:
                self._run_autosync(source)
            while interval > 0:
                threading.Event().wait(interval)
                self._run_autosync(source)

        self._autosync_thread = threading.Thread(target=loop, daemon=True)
        self._autosync_thread.start()

    def _run_autosync(self, source: str) -> None:
        options = dict(self.product.plugins.get(source, {}))
        result = self._start_sync(source, options)
        if not isinstance(result, str):
            return
        self._wait_job(result)

    def _wait_job(self, job_id: str) -> None:
        """Дождаться задачи и запомнить итог для статуса."""
        while True:
            with self._jobs_lock:
                job = self._jobs.get(job_id)
                if job is None or job["status"] != "running":
                    if job is not None:
                        self._last_sync = dict(job)
                    return
            threading.Event().wait(0.2)

    def _v1_setup(self) -> Response:
        """Состояние мастера: нужен ли он и какие шаблоны есть.

        Папка — та, что обслуживает сервер (`product.base`), а не присланная
        клиентом: путь по HTTP не принимается (ADR-0020).
        """
        config_exists, templates = setup_state(self.product.base)
        return 200, {
            "base": str(self.product.base),
            "needs_setup": not config_exists,
            "templates": [
                {"name": item.name, "summary": item.summary, "store": item.store}
                for item in templates
            ],
        }

    def _v1_setup_template(self, body: bytes | None) -> tuple[str | None, Response | None]:
        try:
            payload = _json(body)
        except ValueError as error:
            return None, (400, _v1_error("invalid_body", str(error)))
        name = payload.get("template")
        if not isinstance(name, str) or not name:
            return None, (400, _v1_error("invalid_template", "template is required"))
        return name, None

    async def _v1_setup_preview(self, body: bytes | None) -> Response:
        name, failure = self._v1_setup_template(body)
        if failure is not None or name is None:
            return failure or (400, _v1_error("invalid_template", "template is required"))
        try:
            view = await preview_setup(self.product.base, name, self.product.core.storage)
        except ValueError as error:
            return 400, _v1_error("unknown_template", str(error))
        return 200, _setup_payload(view)

    async def _v1_setup_apply(self, body: bytes | None) -> Response:
        name, failure = self._v1_setup_template(body)
        if failure is not None or name is None:
            return failure or (400, _v1_error("invalid_template", "template is required"))
        try:
            view, errors = await apply_setup(self.product.base, name, self.product.core.storage)
        except ValueError as error:
            return 400, _v1_error("unknown_template", str(error))
        if errors:
            return 422, {"errors": [_dump(error) for error in errors]}
        return 200, _setup_payload(view)

    def _v1_recent(self) -> Response:
        """Недавние проекты: только чтение.

        Открыть проект по HTTP нельзя (ADR-0020): путь принимает только
        `agoralar open` или мост оболочки. Поэтому список — справка, а не
        действие с путём.
        """
        return 200, {
            "recent": [
                {
                    "path": item.path,
                    "name": item.name,
                    "exists": item.exists,
                    "has_config": item.has_config,
                }
                for item in list_projects()
            ]
        }

    def _v1_sources(self) -> Response:
        """Источники из реестра и их настроенные секции конфига."""
        sources = [
            {
                "name": manifest.name,
                "options": dict(self.product.plugins.get(manifest.name, {})),
            }
            for manifest in self.product.registry.available
            if manifest.kind.value == "source"
        ]
        return 200, {"sources": sources}

    def _v1_sync(self, body: bytes | None) -> Response:
        """Запустить синхронизацию источника в фоне; вернуть id задачи.

        Синхронизация 10k файлов не должна подвешивать вкладку, поэтому здесь
        только постановка задачи: прогресс клиент читает из `/api/v1/jobs/{id}`.
        """
        try:
            payload = _json(body)
        except ValueError as error:
            return 400, _v1_error("invalid_body", str(error))
        source_name = payload.get("source")
        if not isinstance(source_name, str) or not source_name:
            return 400, _v1_error("invalid_source", "source is required")
        raw_options = payload.get("options")
        if raw_options is not None and not isinstance(raw_options, dict):
            return 400, _v1_error("invalid_source", "options must be an object")
        # Тело перекрывает секцию `[plugins.<имя>]`: обычно UI вообще ничего не
        # передаёт и источник берёт настройки из конфига.
        options = {
            **self.product.plugins.get(source_name, {}),
            **(raw_options or {}),
        }

        try:
            manifest = self.product.registry.get(source_name)
        except UnknownPluginError as error:
            return 404, _v1_error("unknown_plugin", str(error))
        if manifest.kind.value != "source":
            return 400, _v1_error(
                "invalid_source", f"plugin {source_name!r} is {manifest.kind.value}, not source"
            )

        started = self._start_sync(source_name, options)
        if not isinstance(started, str):
            return started
        return 202, {"job": {"id": started, "status": "running"}}

    def _start_sync(self, source_name: str, options: dict[str, Any]) -> str | Response:
        """Поставить задачу синхронизации; вернуть id или готовый отказ."""
        job_id = uuid4().hex
        with self._jobs_lock:
            if any(job["status"] == "running" for job in self._jobs.values()):
                return 409, _v1_error("sync_running", "another sync is already running")
            self._jobs[job_id] = {
                "id": job_id,
                "source": source_name,
                "status": "running",
                "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "finished_at": None,
                "scanned": 0,
                "applied": 0,
                "error": None,
                "cancel_requested": False,
            }
        threading.Thread(
            target=self._run_sync_job,
            args=(job_id, source_name, options),
            daemon=True,
        ).start()
        return job_id

    def _v1_job(self, job_id: str) -> Response:
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job is None:
                return 404, _v1_error("job_not_found", f"job {job_id!r} not found")
            return 200, {"job": dict(job)}

    def _v1_cancel(self, job_id: str) -> Response:
        """Попросить задачу остановиться.

        Отмена кооперативная: скан источника и запись пачки прерывать на
        середине нельзя (пачка атомарна), поэтому флаг проверяется на
        границах — после скана и перед применением плана.
        """
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job is None:
                return 404, _v1_error("job_not_found", f"job {job_id!r} not found")
            if job["status"] != "running":
                return 409, _v1_error(
                    "job_not_running", f"job is {job['status']}, nothing to cancel"
                )
            job["cancel_requested"] = True
            return 202, {"job": dict(job)}

    def _run_sync_job(self, job_id: str, source_name: str, options: dict[str, Any]) -> None:
        """Тело фоновой задачи: скан → план → применение."""
        try:
            asyncio.run(self._sync_job(job_id, source_name, options))
        except Exception as error:  # задача не должна валить сервер
            _LOG.exception("sync job failed")
            with self._jobs_lock:
                job = self._jobs.get(job_id)
                if job is not None:
                    job.update(
                        status="failed",
                        finished_at=datetime.now(UTC).isoformat(timespec="seconds"),
                        error=str(error),
                    )

    async def _sync_job(self, job_id: str, source_name: str, options: dict[str, Any]) -> None:
        manifest = self.product.registry.get(source_name)
        source = manifest.factory(options)
        if not isinstance(source, IEntitySource):
            raise ValueError(f"plugin {source_name!r} is not an entity source")
        source_id = str(options.get("source_id", ""))
        storage = self.product.core.storage
        scanned = [entity async for entity in source.scan()]
        if self._cancelled(job_id):
            self._finish(job_id, "cancelled", scanned=len(scanned))
            return
        existing = await storage.list_entities(include_deleted=True)
        plan = plan_sync(scanned, existing, SyncPolicy(source_id=source_id, complete=True))
        if self._cancelled(job_id):
            self._finish(job_id, "cancelled", scanned=len(scanned))
            return
        applied = await apply_plan(storage, plan)
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job.update(
                    status="done",
                    finished_at=datetime.now(UTC).isoformat(timespec="seconds"),
                    scanned=len(scanned),
                    applied=applied,
                )

    def _cancelled(self, job_id: str) -> bool:
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            return bool(job and job.get("cancel_requested"))

    def _finish(self, job_id: str, status: str, *, scanned: int = 0, applied: int = 0) -> None:
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job.update(
                status=status,
                finished_at=datetime.now(UTC).isoformat(timespec="seconds"),
                scanned=scanned,
                applied=applied,
            )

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

    async def _v1_stats(self) -> Response:
        schema = await self.product.core.schema()
        entities = await self.product.core.storage.list_entities(include_deleted=True)
        artifacts = await self.product.core.storage.list_artifacts()
        stats = store_stats(self.product.store, schema, entities, artifacts)
        return 200, stats.as_dict()

    def _authorized(self, headers: Mapping[str, str] | None) -> bool:
        """Сверить bearer-токен без утечки длины/префикса (`compare_digest`)."""
        if headers is None:
            return False
        presented = headers.get("Authorization") or headers.get("authorization") or ""
        scheme, _, value = presented.partition(" ")
        if scheme.lower() != "bearer" or not value:
            return False
        assert self.token is not None  # вызывается только при включённом токене
        return secrets.compare_digest(value.strip(), self.token)

    # ----------------------------------------------------------- обработчики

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

    # ----------------------------------------------------------- артефакты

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


def _setup_payload(view: Any) -> dict[str, Any]:
    """Превью мастера в JSON: без доменных типов наружу."""
    return {
        "base": view.base,
        "config_exists": view.config_exists,
        "template": view.template,
        "axes_to_add": list(view.axes_to_add),
        "scalars_to_add": list(view.scalars_to_add),
        "plugins": view.plugins,
    }


def _journal(product: Product, entry: Any) -> None:
    """Записать действие в журнал, если хранилище его ведёт."""
    if product.journal is not None:
        product.journal.append([entry])


#: ETag в v1 — ревизия объекта: `"r5"` (ADR-0021). Хеш тела не годится:
#: `If-Match` обязан давать `expected_rev` без разбора документа.
def _etag(entity: Entity) -> str:
    return f'"r{entity.rev}"'


def _parse_etag(value: str) -> int | None:
    """`"r5"` / `W/"r5"` → 5; всё остальное → `None`."""
    text = value.strip()
    if text.startswith("W/"):
        text = text[2:]
    if len(text) < 4 or text[0] != '"' or text[-1] != '"' or text[1] != "r":
        return None
    try:
        return int(text[2:-1])
    except ValueError:
        return None


def _header(headers: Mapping[str, str] | None, name: str) -> str | None:
    """Заголовок без учёта регистра: клиенты присылают по-разному."""
    if not headers:
        return None
    wanted = name.lower()
    for key, value in headers.items():
        if key.lower() == wanted:
            return value
    return None


def _patches(raw: Any) -> tuple[FacetPatch, ...]:
    """Тело `ops` → операции `bulk_patch`."""
    if not isinstance(raw, list) or not raw:
        raise ValueError("ops must be a non-empty list")
    patches: list[FacetPatch] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("each op must be an object with axis, mode, values")
        axis = item.get("axis")
        mode = item.get("mode")
        values = item.get("values") or []
        if not isinstance(axis, str) or not axis:
            raise ValueError("op.axis must be a non-empty string")
        if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
            raise ValueError(f"op.values for {axis!r} must be a list of strings")
        try:
            patches.append(FacetPatch(axis=axis, mode=str(mode), values=tuple(values)))
        except ValueError as error:
            raise ValueError(str(error)) from error
    return tuple(patches)


def _browser_request(headers: Mapping[str, str] | None) -> bool:
    """Признак запроса из браузера: он всегда шлёт `Origin` или `Sec-Fetch-Site`.

    curl, скрипты и CLI не шлют ни того, ни другого, а веб-страница скрыть их
    не может — значит для таких запросов CSRF-правило неприменимо.
    """
    return _header(headers, "Origin") is not None or _header(headers, "Sec-Fetch-Site") is not None


def _external_asset(root: Path, route: str) -> tuple[bytes, str] | None:
    """Файл внешнего UI: путь не должен выходить за каталог сборки."""
    stripped = route.lstrip("/")
    name = f"{stripped}index.html" if not stripped or stripped.endswith("/") else stripped
    if any(part in {"", ".", ".."} for part in Path(name).parts):
        return None
    target = (root / name).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        return None
    content_type = STATIC_TYPES.get(target.suffix)
    if content_type is None:
        return None
    return target.read_bytes(), content_type


def _cookie(headers: Mapping[str, str] | None, name: str) -> str | None:
    """Значение cookie из заголовка `Cookie` (без библиотеки)."""
    raw = _header(headers, "Cookie")
    if not raw:
        return None
    for chunk in raw.split(";"):
        key, _, value = chunk.strip().partition("=")
        if key == name:
            return value
    return None


def _same_origin(
    headers: Mapping[str, str] | None,
    allow_origins: frozenset[str] = frozenset(),
) -> bool:
    """Не пришёл ли меняющий запрос с чужой страницы (ADR-0020, 5.7).

    Защита от CSRF для локального сервиса: браузер обязан прислать `Origin`
    на POST/PUT/DELETE, а `Sec-Fetch-Site` явно говорит `cross-site`.
    Запросы без `Origin` (curl, скрипты, CLI) не блокируются: это локальные
    процессы того же пользователя, и токен для них — отдельный рубеж.
    """
    origin = _header(headers, "Origin")
    if origin is not None:
        host = urlparse(origin).hostname
        if host not in LOOPBACK_HOSTS and origin.rstrip("/") not in allow_origins:
            return False
    site = _header(headers, "Sec-Fetch-Site")
    return site is None or site in {"same-origin", "same-site", "none"}


def _v1_error(code: str, message: str, **context: Any) -> dict[str, Any]:
    """Единая форма ошибки v1: код машинно-читаемый, контекст — поля."""
    error: dict[str, Any] = {"code": code, "message": message}
    error.update({key: value for key, value in context.items() if value is not None})
    return {"error": error}


def _int_param(params: dict[str, list[str]], name: str, default: int) -> int:
    raw = params.get(name, [str(default)])[0]
    try:
        return int(raw)
    except ValueError:
        return default


def _json(body: bytes | None) -> dict[str, Any]:
    if not body:
        raise ValueError("request body is required")
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"invalid JSON: {error}") from error
    if not isinstance(payload, dict):
        raise ValueError("request body must be a JSON object")
    return payload


def _dump(value: Any) -> dict[str, Any]:
    if isinstance(value, DomainError):
        return {"code": value.code.value, "detail": value.detail, "axis": value.axis}
    dumped: Any = json.loads(value.model_dump_json())
    return dict(dumped)


def _known(route: str, parts: list[str]) -> bool:
    """Существует ли путь при другом методе."""
    known_paths = {
        "/health",
        "/schema",
        "/axes",
        "/scalars",
        "/query",
        "/plugins",
        "/artifacts",
    }
    if route in known_paths:
        return True
    return len(parts) == 2 and parts[0] in {"objects", "artifacts"}


__all__ = ["HttpApi", "Response"]


def _stream_chunks(stream: Any, chunk_size: int = 1 << 20) -> Iterable[bytes]:
    """Куски файла с закрытием потока после выдачи."""
    try:
        while chunk := stream.read(chunk_size):
            yield chunk
    finally:
        stream.close()
