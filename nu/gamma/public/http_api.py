"""HTTP-интерфейс продукта: маршрутизация отдельно от транспорта.

Здесь нет доменной логики: разбор JSON → вызов контрактов ядра → JSON.
Транспорт (сокеты) живёт в `http_server.py`, поэтому маршруты тестируются
без сети.
"""

from __future__ import annotations

import logging
import secrets
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote

from nu.gamma.public.api_contract import API_HEADER, API_VERSION, ENDPOINTS, accepts_api
from nu.gamma.public.http_helpers import (  # noqa: F401 - реэкспорт для клиентов
    LOOPBACK_HOSTS,
    OPEN_PATH,
    STATIC_TYPES,
    Response,
    _browser_request,
    _cookie,
    _dump,
    _etag,
    _external_asset,
    _header,
    _int_param,
    _journal,
    _json,
    _known,
    _parse_etag,
    _patches,
    _same_origin,
    _setup_payload,
    _v1_error,
)
from nu.gamma.public.http_helpers import (
    SESSION_COOKIE as SESSION_COOKIE,
)
from nu.gamma.public.routes.artifacts import ArtifactRoutes
from nu.gamma.public.routes.auth import AuthRoutes
from nu.gamma.public.routes.graph import GraphRoutes
from nu.gamma.public.routes.legacy import LegacyRoutes
from nu.gamma.public.routes.objects import ObjectRoutes
from nu.gamma.public.routes.projects import ProjectRoutes
from nu.gamma.public.routes.setup import SetupRoutes
from nu.gamma.public.routes.sources import SourceRoutes
from nu.gamma.public.routes.static import StaticRoutes
from nu.gamma.public.routes.stats import StatsRoutes
from nu.gamma.public.routes.sync import SyncRoutes
from nu.psi.contracts.mu import CONTRACT_VERSION, KERNEL_CONTRACT_VERSION, __version__
from nu.psi.product import Product

_LOG = logging.getLogger("agoralar.http")

#: Методы, меняющие состояние: для них проверяется источник запроса.
MUTATING_METHODS = frozenset({"POST", "PUT", "DELETE", "PATCH"})

#: Что в viewer запрещено: правка модели и журнала. Синхронизация, анализ и
#: артефакты разрешены — это производные данные (ADR-0034 §2).
ABSTRACT_MODEL_WRITES = frozenset({("POST", "patch"), ("POST", "undo")})


def _model_write(method: str, parts: Sequence[str]) -> bool:
    """Запрос меняет модель, а не производные данные."""
    prefixed = len(parts) >= 2 and parts[0] == "api" and parts[1] == "v1"
    rest = parts[2:] if prefixed else list(parts)
    if not rest:
        return False
    if (method, rest[0]) in ABSTRACT_MODEL_WRITES:
        return True
    return rest[0] == "objects" and method in {"PUT", "PATCH", "DELETE"}


#: Каталог статики UI (лежит рядом с модулем, работает при любом имени пакета).
STATIC_DIR = Path(__file__).parent / "static"


class HttpApi(
    GraphRoutes,
    AuthRoutes,
    StaticRoutes,
    ArtifactRoutes,
    ObjectRoutes,
    ProjectRoutes,
    SourceRoutes,
    SyncRoutes,
    SetupRoutes,
    StatsRoutes,
    LegacyRoutes,
):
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
        session_auth: bool = False,
        settings_dir: Path | None = None,
        has_profile: bool = True,
    ) -> None:
        self.product = product
        #: Каталог настроек проекта (`projects/<id>`): мастер первого запуска
        #: пишет `project.toml` туда, а не в папку архива (ADR-0029 §3).
        self.settings_dir = Path(settings_dir) if settings_dir is not None else None
        #: Есть ли у проекта профиль источника. Без него синхронизация из UI
        #: пишет сырые скаляры источника и падает на схеме (ADR-0046): такую
        #: папку сначала добавляют источником и импортируют.
        self.has_profile = has_profile
        self.token = token or None
        #: Внешний интерфейс (ADR-0023, S2): свой каталог сборки вместо
        #: встроенной статики. `None` — встроенный клиент.
        self.ui_dir = Path(ui_dir).resolve() if ui_dir is not None else None
        #: Что отдаётся клиенту: installed/fallback/directory (ADR-0023 S4).
        self.ui_description = ui_description
        #: App-режим (ADR-0028): cookie после /pair считается аутентификацией.
        self.session_auth = session_auth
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
        # id в пути бывают не-ASCII (технический id проекта: slug + дата):
        # сегменты приходят percent-encoded, искать надо раскодированными.
        parts = [unquote(part) for part in route.split("/") if part]

        if method == "OPTIONS" and (route == "/api/v1" or route.startswith("/api/v1/")):
            return self._preflight(headers)

        if method in MUTATING_METHODS:
            if self.product.mode == "viewer" and _model_write(method, parts):
                return 403, {
                    "error": (
                        "режим viewer: правка модели запрещена; "
                        "включите internal, чтобы менять данные"
                    )
                }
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

    # ------------------------------------------------------------- API v1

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
        if head == "pair" and len(parts) == 1 and method == "POST":
            return self._v1_pair(headers)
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
        # Внешние источники (ADR-0046) — папки-архивы. Путь `folders`, а не
        # `sources`: `/api/v1/sources` уже занят списком плагинов-источников
        # (его читает UI 0.5.0). Перенос — после UI 0.6.0, см. PLAN §3.9.
        if head == "folders" and len(parts) == 1:
            if method == "GET":
                return self._v1_folders()
            if method == "POST":
                return self._v1_add_folder(body)
        if head == "folders" and len(parts) == 2:
            if method == "GET":
                return self._v1_folder(parts[1])
            if method == "DELETE":
                return self._v1_remove_folder(parts[1], params)
        if head == "projects" and len(parts) == 1:
            if method == "GET":
                return self._v1_projects()
            if method == "POST":
                return self._v1_add_project(body)
        if head == "projects" and len(parts) == 2 and parts[1] == "import" and method == "POST":
            return self._v1_import_project(body)
        if head == "projects" and len(parts) == 2:
            if method == "GET":
                return self._v1_project(parts[1])
            if method == "DELETE":
                return self._v1_remove_project(parts[1], params)
        if head == "projects" and len(parts) == 3 and method == "POST":
            if parts[2] == "touch":
                return self._v1_touch_project(parts[1])
            if parts[2] == "relink":
                return self._v1_relink_project(parts[1], body)
        return 404, _v1_error("not_found", f"no v1 route {'/'.join(parts)}")

    # ----------------------------------------------------------- обработчики

    # ----------------------------------------------------------- артефакты


#: ETag в v1 — ревизия объекта: `"r5"` (ADR-0021). Хеш тела не годится:
#: `If-Match` обязан давать `expected_rev` без разбора документа.


__all__ = ["HttpApi", "Response"]
