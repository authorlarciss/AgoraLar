"""Автопоиск UI: entry point, requires_api, выбор и прозрачность (S4+)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

import nu.gamma.public.ui as ui_module
from nu.gamma.public.ui import UIInfo, describe_ui, find_installed_ui, resolve_ui
from nu.psi import build_product
from nu.psi.contracts.alpha import Config


class FakeApi:
    """Минимум от HttpApi для CLI-ветки serve без сокетов."""

    def start_autosync(self) -> None:
        return None


class FakePoint:
    def __init__(self, value: object) -> None:
        self._value = value

    def load(self) -> object:
        if isinstance(self._value, Exception):
            raise self._value
        return self._value


def ui_dir(tmp_path: Path) -> Path:
    target = tmp_path / "ui"
    target.mkdir()
    (target / "index.html").write_text("ui", encoding="utf-8")
    return target


def descriptor(
    path: Path, requires_api: str = ">=1,<2", version: str = "0.2.0"
) -> Mapping[str, Any]:
    return {"path": str(path), "version": version, "requires_api": requires_api}


def test_installed_ui_is_found(tmp_path: Path) -> None:
    target = ui_dir(tmp_path)
    info = find_installed_ui([FakePoint(lambda: descriptor(target))])  # type: ignore[list-item]
    assert info == UIInfo(source="installed", path=target, version="0.2.0")
    assert info.usable


def test_missing_ui_falls_back_to_builtin() -> None:
    info = find_installed_ui([])
    assert info.source == "builtin"
    assert "не установлен" in (info.reason or "")
    assert not info.usable


def test_incompatible_api_is_reported(tmp_path: Path) -> None:
    target = ui_dir(tmp_path)
    info = find_installed_ui(
        [FakePoint(lambda: descriptor(target, requires_api=">=2,<3"))]  # type: ignore[list-item]
    )
    assert info.source == "incompatible"
    assert "требует API" in (info.reason or "")
    assert not info.usable


def test_ui_without_anchor_is_rejected(tmp_path: Path) -> None:
    target = ui_dir(tmp_path)
    payload = {"path": str(target), "version": "0.2.0"}
    info = find_installed_ui([FakePoint(lambda: payload)])  # type: ignore[list-item]
    assert info.source == "incompatible" and "requires_api" in (info.reason or "")


def test_ui_without_index_is_rejected(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    info = find_installed_ui([FakePoint(lambda: descriptor(empty))])  # type: ignore[list-item]
    assert info.source == "incompatible" and "index.html" in (info.reason or "")


def test_broken_entry_point_is_reported() -> None:
    info = find_installed_ui([FakePoint(RuntimeError("boom"))])  # type: ignore[list-item]
    assert info.source == "incompatible" and "boom" in (info.reason or "")


def test_garbage_descriptor_is_rejected() -> None:
    info = find_installed_ui([FakePoint(lambda: 42)])  # type: ignore[list-item]
    assert info.source == "incompatible" and "не описание" in (info.reason or "")


def test_explicit_choices(tmp_path: Path) -> None:
    builtin = resolve_ui("builtin")
    assert builtin.source == "builtin" and not builtin.usable

    target = ui_dir(tmp_path)
    explicit = resolve_ui(str(target))
    assert explicit.source == "directory" and explicit.path == target


def test_describe_covers_all_sources(tmp_path: Path) -> None:
    target = ui_dir(tmp_path)
    assert "installed agoralar-ui 0.2.0" in describe_ui(
        UIInfo(source="installed", path=target, version="0.2.0")
    )
    assert "directory" in describe_ui(UIInfo(source="directory", path=target))
    assert "несовместим" in describe_ui(UIInfo(source="incompatible", reason="x"))
    assert "deprecated" in describe_ui(UIInfo(source="builtin"))


def test_status_reports_selected_ui() -> None:
    import asyncio

    from nu.gamma.public import HttpResolver

    product = build_product(config=Config(store="memory"))
    api = HttpResolver().make_http_api(product, ui_description="installed agoralar-ui 0.2.0")
    result = asyncio.run(api.handle("GET", "/api/v1/status", None))
    payload = result[1]
    assert isinstance(payload, dict)
    assert payload["ui"]["description"] == "installed agoralar-ui 0.2.0"

    health = asyncio.run(api.handle("GET", "/health", None))
    body = health[1]
    assert isinstance(body, dict)
    assert body["ui"] == "installed agoralar-ui 0.2.0"


def test_serve_uses_installed_ui(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from nu.gamma._internal.cli import main
    from nu.gamma.public import resolver as resolver_module

    target = ui_dir(tmp_path)
    captured: dict[str, Any] = {}

    def fake_serve(
        self: object,
        api: object,
        host: str,
        port: int,
        *,
        open_browser: bool = False,
        ready_json: bool = False,
    ) -> None:
        captured["api"] = api
        captured["open_browser"] = open_browser
        captured["ready_json"] = ready_json

    def fake_make_api(self: object, product: object, **kwargs: Any) -> object:
        captured["kwargs"] = kwargs
        return FakeApi()

    monkeypatch.setattr(
        ui_module,
        "resolve_ui",
        lambda explicit=None: UIInfo(source="installed", path=target, version="0.2.0"),
    )
    monkeypatch.setattr(resolver_module.HttpResolver, "serve", fake_serve)
    monkeypatch.setattr(resolver_module.HttpResolver, "make_http_api", fake_make_api)

    assert main(["--store", "memory", "serve", "--host", "127.0.0.1", "--port", "0"]) == 0
    assert captured["kwargs"]["ui_dir"] == target
    assert "installed agoralar-ui 0.2.0" in captured["kwargs"]["ui_description"]
    assert captured["open_browser"] is False, "в тестах нет TTY — браузер не открываем"
    assert "deprecated" not in capsys.readouterr().err


def test_serve_falls_back_when_ui_incompatible(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from nu.gamma._internal.cli import main
    from nu.gamma.public import resolver as resolver_module

    captured: dict[str, Any] = {}
    monkeypatch.setattr(
        ui_module,
        "resolve_ui",
        lambda explicit=None: UIInfo(source="incompatible", version="9", reason="нужен API 2"),
    )
    monkeypatch.setattr(resolver_module.HttpResolver, "serve", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        resolver_module.HttpResolver,
        "make_http_api",
        lambda self, product, **kwargs: captured.update(kwargs) or FakeApi(),
    )

    assert main(["--store", "memory", "serve", "--host", "127.0.0.1", "--port", "0"]) == 0
    err = capsys.readouterr().err
    assert "несовместим" in err and "нужен API 2" in err
    assert captured["ui_dir"] is None


def test_browser_is_opt_in_only() -> None:
    import argparse

    from nu.gamma._internal.cli import should_open_browser

    args = argparse.Namespace(host="127.0.0.1")
    assert not should_open_browser(args, interactive=True)
    assert not should_open_browser(args, interactive=False)

    forced = argparse.Namespace(host="0.0.0.0", open=True)
    assert should_open_browser(forced, interactive=False)


def test_serve_open_flags_reach_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from nu.gamma._internal.cli import main
    from nu.gamma.public import resolver as resolver_module

    captured: dict[str, bool] = {}

    class Api:
        def start_autosync(self) -> None:
            return None

    def fake_serve(
        self: object,
        api: object,
        host: str,
        port: int,
        *,
        open_browser: bool = False,
        ready_json: bool = False,
    ) -> None:
        captured["open_browser"] = open_browser
        captured["ready_json"] = ready_json

    monkeypatch.setattr(
        ui_module,
        "resolve_ui",
        lambda explicit=None: UIInfo(source="builtin", reason="тест"),
    )
    monkeypatch.setattr(resolver_module.HttpResolver, "serve", fake_serve)
    monkeypatch.setattr(
        resolver_module.HttpResolver,
        "make_http_api",
        lambda self, product, **kwargs: Api(),
    )

    assert main(["--store", "memory", "serve", "--host", "127.0.0.1", "--port", "0", "--open"]) == 0
    assert captured["open_browser"] is True
    assert captured["ready_json"] is False

    assert (
        main(["--store", "memory", "serve", "--host", "127.0.0.1", "--port", "0", "--no-open"]) == 0
    )
    assert captured["open_browser"] is False
