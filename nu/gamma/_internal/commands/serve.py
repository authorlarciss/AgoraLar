"""Модуль CLI: запуск сервера."""

from __future__ import annotations

import argparse
import os
import sys
from typing import TextIO

from nu.gamma._internal.commands.common import CliError
from nu.psi.contracts.alpha import Config
from nu.psi.product import Product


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


async def run_serve(args: argparse.Namespace, product: Product, config: Config) -> int:
    """Поднять HTTP-сервер с выбранным UI (ADR-0025/0028)."""
    from nu.psi.contracts.gamma import HttpResolver

    token = serve_token(args)
    if token is None and not is_loopback(args.host):
        raise CliError(
            f"refusing to listen on {args.host} without auth: set --token or AGORALAR_TOKEN"
        )
    from nu.gamma.public.ui import describe_ui, resolve_ui

    choice = resolve_ui(args.ui)
    if choice.source == "builtin":
        warn_builtin_ui()
    elif choice.source == "incompatible":
        print(f"warning: {describe_ui(choice)}", file=sys.stderr)
    ui_dir = choice.path if choice.usable else None
    if ui_dir is not None and not (ui_dir / "index.html").is_file():
        raise CliError(f"--ui: в {ui_dir} нет index.html")
    if choice.source != "directory":
        print(f"ui: {describe_ui(choice)}", file=sys.stderr)
    resolver = HttpResolver()
    api = resolver.make_http_api(
        product,
        token=token,
        allow_origins=args.allow_origin,
        ui_dir=ui_dir,
        ui_description=describe_ui(choice),
        session_auth=bool(getattr(args, "session_auth", False)),
        settings_dir=config.data.parent if config.data is not None else None,
        has_profile=config.profile is not None,
    )
    api.start_autosync()
    resolver.serve(
        api,
        args.host,
        args.port,
        open_browser=should_open_browser(args),
        ready_json=bool(getattr(args, "ready_json", False)),
    )
    return 0


def run_desktop_cmd(args: argparse.Namespace, product: Product) -> int:
    """Открыть нативное окно (основной UI, ADR-0026)."""
    from nu.gamma._internal.desktop import DesktopUnavailableError, run_desktop

    try:
        run_desktop(product, port=args.port, browser=args.browser)
    except DesktopUnavailableError as error:
        raise CliError(str(error)) from error
    return 0
