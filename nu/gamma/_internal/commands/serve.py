"""Модуль CLI: запуск сервера."""

from __future__ import annotations

import argparse
import os
import sys
from typing import TextIO


def serve_token(args: argparse.Namespace) -> str | None:
    """Токен HTTP: аргумент, иначе переменная окружения, иначе нет."""
    raw = args.token or os.environ.get("AGORALAR_TOKEN")
    return raw or None


def should_open_browser(args: argparse.Namespace, *, interactive: bool | None = None) -> bool:
    """Открывать ли браузер после старта сервера.

    Браузер — не основной UI: нативное окно даёт `agoralar desktop`. Здесь
    только явный `--open` (диагностика и серверные сценарии); по умолчанию
    сервер просто работает. `interactive` оставлен для совместимости тестов
    и намеренно ни на что не влияет.
    """
    del interactive
    return bool(getattr(args, "open", False))


def is_loopback(host: str) -> bool:
    """Слушать без токена можно только на петле."""
    return host in {"localhost", "::1", "[::1]"} or host.startswith("127.")


def warn_builtin_ui(stream: TextIO | None = None) -> None:
    """Встроенный UI — deprecated (ADR-0023 S4): подсказать внешний проект."""
    print(
        "warning: встроенный UI устарел (deprecated). Соберите agoralar-ui "
        "(`npm run build`) и запустите `agoralar serve --ui dist "
        "--allow-origin <origin>`",
        file=stream or sys.stderr,
    )
