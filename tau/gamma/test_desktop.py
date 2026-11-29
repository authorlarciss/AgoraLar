"""Десктоп-оболочка: обвязка без реального окна (5.2).

GUI в песочнице не поднять, поэтому проверяем шов: сервер поднимается на
свободном порту, окно создаётся с правильным URL и мостом, диалог папки
возвращает путь, окно закрывается — сервер гасится.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path
from typing import Any

import pytest

from nu.gamma._internal import desktop
from nu.psi import build_product
from nu.psi.contracts.alpha import Config


class FakeServer:
    def __init__(self, port: int) -> None:
        self.server_address = ("127.0.0.1", port)
        self.started = False
        self.stopped = False

    def serve_forever(self) -> None:
        self.started = True

    def shutdown(self) -> None:
        self.stopped = True

    def server_close(self) -> None:
        pass


class FakeWindow:
    def __init__(self, folder: list[str] | None) -> None:
        self.folder = folder or []
        self.bridge: Any = None

    def create_file_dialog(self, kind: str) -> list[str]:
        assert kind == "folder"
        return self.folder


@pytest.fixture
def fake_webview(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    calls: dict[str, Any] = {"windows": [], "started": False}
    module = types.SimpleNamespace(FOLDER_DIALOG="folder")

    def create_window(title: str, url: str, js_api: Any) -> FakeWindow:
        window = FakeWindow(["/tmp/archive"])
        calls["windows"].append({"title": title, "url": url, "js_api": js_api})
        return window

    def start() -> None:
        calls["started"] = True

    module.create_window = create_window
    module.start = start
    monkeypatch.setitem(sys.modules, "webview", module)
    return calls


def test_run_desktop_opens_window_and_stops_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_webview: dict[str, Any]
) -> None:
    server = FakeServer(4321)
    monkeypatch.setattr(desktop, "webview_server", lambda api, host, port: server)
    product = build_product(config=Config(store="json", data=tmp_path / "vault.json"))

    desktop.run_desktop(product)

    assert fake_webview["started"] is True
    [window] = fake_webview["windows"]
    assert window["url"] == "http://127.0.0.1:4321/"
    assert isinstance(window["js_api"], desktop.DesktopBridge)
    assert server.stopped is True, "окно закрыто — сервер погашен"


def test_bridge_picks_folder_and_remembers_recent(fake_webview: dict[str, Any]) -> None:
    bridge = desktop.DesktopBridge()
    bridge.window = FakeWindow(["/tmp/archive"])

    assert bridge.pick_folder() == "/tmp/archive"
    assert bridge.recent == ["/tmp/archive"]

    bridge.window = FakeWindow([])
    assert bridge.pick_folder() is None


def test_bridge_open_project_validates_path(tmp_path: Path) -> None:
    bridge = desktop.DesktopBridge()
    (tmp_path / "agoralar.toml").write_text('store = "sqlite"\n', encoding="utf-8")

    result = bridge.open_project(str(tmp_path))
    assert result["ok"] is True
    assert result["has_config"] is True
    assert result["has_marker"] is False
    assert bridge.recent == [str(tmp_path.resolve())]

    missing = bridge.open_project(str(tmp_path / "ghost"))
    assert missing["ok"] is False


def test_missing_pywebview_reports_install_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "webview", None)
    product = build_product()
    with pytest.raises(desktop.DesktopUnavailableError, match="agoralar\\[desktop\\]"):
        desktop.run_desktop(product)


def test_desktop_prints_url_before_opening_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    server = FakeServer(4322)
    monkeypatch.setattr(desktop, "webview_server", lambda api, host, port: server)
    calls: dict[str, Any] = {"started": False}
    module = types.SimpleNamespace(
        FOLDER_DIALOG="folder",
        create_window=lambda title, url, js_api: FakeWindow([]),
        start=lambda: calls.update(started=True),
    )
    monkeypatch.setitem(sys.modules, "webview", module)
    product = build_product(config=Config(store="json", data=tmp_path / "vault.json"))

    desktop.run_desktop(product)

    assert "agoralar desktop: http://127.0.0.1:4322/" in capsys.readouterr().out
    assert calls["started"] is True


def test_browser_mode_does_not_need_webview(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """--browser: диагностика без webview, окно не создаётся."""
    calls: dict[str, Any] = {}

    def fake_serve(api: Any, host: str, port: int, *, open_browser: bool) -> None:
        calls.update(host=host, port=port, open_browser=open_browser)

    monkeypatch.setitem(sys.modules, "webview", None)
    monkeypatch.setattr(desktop, "_serve", fake_serve)
    product = build_product(config=Config(store="json", data=tmp_path / "vault.json"))

    desktop.run_desktop(product, port=1234, browser=True)

    assert calls == {"host": "127.0.0.1", "port": 1234, "open_browser": True}


def test_sigint_handler_destroys_window_and_stops_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ctrl+C в терминале должен закрыть окно, а не оставить процесс висеть."""
    import signal as signal_module
    import threading

    server = FakeServer(4323)
    monkeypatch.setattr(desktop, "webview_server", lambda api, host, port: server)
    destroyed = threading.Event()

    class StoppableWindow(FakeWindow):
        def destroy(self) -> None:
            destroyed.set()

    window = StoppableWindow([])
    module = types.SimpleNamespace(
        FOLDER_DIALOG="folder",
        create_window=lambda title, url, js_api: window,
        start=lambda: None,
    )
    monkeypatch.setitem(sys.modules, "webview", module)

    handlers: dict[int, Any] = {}

    def fake_signal(signum: int, handler: Any) -> Any:
        handlers[signum] = handler
        return handler

    monkeypatch.setattr("signal.signal", fake_signal)
    product = build_product(config=Config(store="json", data=tmp_path / "vault.json"))

    desktop.run_desktop(product)

    assert server.stopped is True
    handler = handlers[signal_module.SIGINT]
    handler(signal_module.SIGINT, None)
    assert destroyed.wait(timeout=2), "обработчик SIGINT закрывает окно"


def test_desktop_uses_installed_ui(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_webview: dict[str, Any]
) -> None:
    """Оболочка находит установленный UI так же, как serve (ADR-0025)."""
    from nu.gamma.public.ui import UIInfo

    ui_root = tmp_path / "ui"
    ui_root.mkdir()
    (ui_root / "index.html").write_text("ui", encoding="utf-8")
    captured: dict[str, Any] = {}

    class Resolver:
        def make_http_api(self, product: object, **kwargs: Any) -> object:
            captured.update(kwargs)
            return types.SimpleNamespace(start_autosync=lambda: None)

    monkeypatch.setattr(
        desktop,
        "resolve_ui",
        lambda explicit=None: UIInfo(source="installed", path=ui_root, version="0.2.0"),
    )
    monkeypatch.setattr(desktop, "HttpResolver", Resolver)
    monkeypatch.setattr(desktop, "webview_server", lambda api, host, port: FakeServer(4322))
    product = build_product(config=Config(store="json", data=tmp_path / "vault.json"))

    desktop.run_desktop(product)

    assert captured["ui_dir"] == ui_root
    assert "installed agoralar-ui 0.2.0" in captured["ui_description"]
