"""Auth и CORS: preflight и проверка bearer-токена."""

from __future__ import annotations

import secrets
from collections.abc import Mapping

from nu.gamma.public.http_helpers import Response, _header, _v1_error


class AuthRoutes:
    """Часть `HttpApi`."""

    token: str | None
    session: str
    allow_origins: frozenset[str]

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
