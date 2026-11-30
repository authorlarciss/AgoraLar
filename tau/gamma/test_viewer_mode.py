"""Режим viewer: правка модели запрещена, источник не трогается (ADR-0034)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from nu.alpha.public import Config
from nu.gamma._internal.cli import main
from nu.iota.public import ConfigError, parse_config, render_config
from nu.psi.contracts.beta import ensure_writable


def run_in(cwd: Path, *argv: str) -> int:
    previous = Path.cwd()
    os.chdir(cwd)
    try:
        return main(list(argv))
    finally:
        os.chdir(previous)


def test_mode_is_parsed_and_rendered() -> None:
    config = parse_config('store = "sqlite"\nmode = "viewer"\n')
    assert config.mode == "viewer"
    assert 'mode = "viewer"' in render_config(config)
    assert parse_config('store = "sqlite"').mode == "internal", "по умолчанию можно править"
    assert "mode" not in render_config(parse_config('store = "sqlite"'))


def test_unknown_mode_is_rejected() -> None:
    with pytest.raises(ConfigError, match="mode"):
        parse_config('store = "sqlite"\nmode = "readonly"\n')


def test_ensure_writable_blocks_viewer() -> None:
    ensure_writable("internal")
    with pytest.raises(PermissionError, match="viewer"):
        ensure_writable("viewer")


def viewer_project(tmp_path: Path) -> None:
    (tmp_path / "agoralar.toml").write_text(
        f'store = "sqlite"\nmode = "viewer"\ndata = "{tmp_path / "vault.sqlite3"}"\n',
        encoding="utf-8",
    )
    assert run_in(tmp_path, "schema", "add-axis", "--name", "tags", "--kind", "categorical") == 0
    assert run_in(tmp_path, "schema", "add-scalar", "--name", "title") == 0


def test_cli_put_is_forbidden_in_viewer(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    viewer_project(tmp_path)
    assert run_in(tmp_path, "put", "--id", "e1", "--kind", "note") == 2
    assert "режим viewer" in capsys.readouterr().err


def test_cli_patch_dry_run_is_allowed_but_apply_is_not(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    viewer_project(tmp_path)
    assert run_in(tmp_path, "patch", "--filter", "tags:contains=x", "--set", "tags=y") == 0
    capsys.readouterr()
    assert (
        run_in(tmp_path, "patch", "--filter", "tags:contains=x", "--set", "tags=y", "--apply") == 2
    )
    assert "режим viewer" in capsys.readouterr().err


def test_cli_undo_is_forbidden(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    viewer_project(tmp_path)
    assert run_in(tmp_path, "undo") == 2
    assert "режим viewer" in capsys.readouterr().err


async def test_http_blocks_model_writes_in_viewer(tmp_path: Path) -> None:
    from nu.gamma.public.http_api import HttpApi
    from nu.psi.product import build_product

    config = Config(store="json", data=tmp_path / "vault.json", mode="viewer")
    api = HttpApi(build_product(config=config))
    status = (await api.handle("PUT", "/api/v1/objects/e1", json.dumps({}).encode()))[0]
    assert status == 403
    status = (await api.handle("POST", "/api/v1/patch", b"{}"))[0]
    assert status == 403
    status = (await api.handle("GET", "/api/v1/objects", None))[0]
    assert status != 403, "чтение в viewer разрешено"
    status = (await api.handle("POST", "/api/v1/sync", b"{}"))[0]
    assert status != 403, "синхронизация — производные данные, а не правка модели"


def test_viewer_sync_does_not_touch_source(tmp_path: Path) -> None:
    tree = tmp_path / "library" / "a" / "b"
    tree.mkdir(parents=True)
    source_file = tree / "clip.mp4"
    source_file.write_bytes(b"video")
    before = source_file.stat().st_mtime_ns
    (tmp_path / "agoralar.toml").write_text(
        f'''store = "sqlite"
mode = "viewer"
data = "{tmp_path / "vault.sqlite3"}"

[plugins.filesystem]
levels = ["owner", "title"]
''',
        encoding="utf-8",
    )
    for axis in ("owner", "title", "format"):
        assert run_in(tmp_path, "schema", "add-axis", "--name", axis, "--kind", "categorical") == 0
    for scalar in ("path", "filename"):
        assert run_in(tmp_path, "schema", "add-scalar", "--name", scalar) == 0
    assert (
        run_in(
            tmp_path,
            "sync",
            "--source",
            "filesystem",
            "--root",
            str(tmp_path / "library"),
            "--source-id",
            "library",
            "--state-file",
            str(tmp_path / "sync.json"),
            "--apply",
        )
        == 0
    )
    assert source_file.stat().st_mtime_ns == before, "источник в viewer неприкосновенен"
