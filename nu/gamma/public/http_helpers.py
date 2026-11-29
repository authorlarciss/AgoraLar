"""Общие помощники HTTP-слоя: ответы, ошибки, заголовки, cookie."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from axislar_core.contracts import DomainError, Entity

from nu.psi.contracts.beta import FacetPatch
from nu.psi.product import Product

#: Тело ответа: JSON (dict) или поток байтов с заголовками (артефакты).
ArtifactBody = Iterable[bytes]
Response = (
    tuple[int, dict[str, Any]]
    | tuple[int, dict[str, Any], dict[str, str]]
    | tuple[int, ArtifactBody, dict[str, str]]
)

#: Имя сессионной cookie: HttpOnly, SameSite=Strict (ADR-0028).
SESSION_COOKIE = "agoralar_session"

#: Хосты, которые считаются «своими» для loopback-режима.
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]"})

#: Путь, который остаётся открытым при включённом токене: пробы живости.
OPEN_PATH = "/health"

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


def _stream_chunks(stream: Any, chunk_size: int = 1 << 20) -> Iterable[bytes]:
    """Куски файла с закрытием потока после выдачи."""
    try:
        while chunk := stream.read(chunk_size):
            yield chunk
    finally:
        stream.close()
