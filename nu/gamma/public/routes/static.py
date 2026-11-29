"""Статика UI: встроенный fallback и внешний каталог."""

from __future__ import annotations

from pathlib import Path

from nu.gamma.public.http_helpers import STATIC_TYPES, _external_asset

#: Каталог встроенной статики (лежит рядом с модулем).
STATIC_DIR = Path(__file__).parent.parent / "static"


class StaticRoutes:
    """Часть `HttpApi`."""

    ui_dir: Path | None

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
