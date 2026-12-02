"""Импорт источника в новый внутренний проект (ADR-0046 §4)."""

from __future__ import annotations

import argparse
from pathlib import Path

import pytest

from nu.gamma._internal.commands.projects import run_project_import
from nu.gamma._internal.commands.sources import run_source


@pytest.fixture
def xdg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    monkeypatch.setenv("AGORALAR_DATA_HOME", str(home / "data"))
    monkeypatch.setenv("AGORALAR_CONFIG_HOME", str(home / "config"))
    monkeypatch.setenv("AGORALAR_CACHE_HOME", str(home / "cache"))
    return home


def vault(tmp_path: Path) -> Path:
    root = tmp_path / "vault"
    root.mkdir()
    (root / "Первая.md").write_text("# Первая\n\nтекст\n", encoding="utf-8")
    return root


def ns(source_id: str, **kwargs: object) -> argparse.Namespace:
    base: dict[str, object] = {"source_id": source_id, "name": None, "yes": True}
    base.update(kwargs)
    return argparse.Namespace(**base)


async def test_import_creates_new_internal_project(
    xdg: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    path = vault(tmp_path)
    run_source(
        argparse.Namespace(command="source-add", path=path, name=None, template="obsidian-vault")
    )
    source_id = capsys.readouterr().out.split()[0]

    assert await run_project_import(ns(source_id, name="Мой архив")) == 0
    out = capsys.readouterr().out
    assert "objects: 1 (note=1)" in out
    assert "imported_from:" in out
    assert "синхронизация проекта: выключена" in out
    project_id = out.split("project ")[1].split()[0]
    data = xdg / "data" / "projects" / project_id
    assert (data / "vault.sqlite3").is_file()
    assert (data / "project.toml").is_file()
    assert 'mode = "internal"' in (data / "project.toml").read_text(encoding="utf-8")
    assert sorted(p.name for p in path.iterdir()) == ["Первая.md"]


async def test_import_without_scan_scans_first(
    xdg: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = vault(tmp_path)
    run_source(
        argparse.Namespace(command="source-add", path=path, name=None, template="obsidian-vault")
    )
    source_id = capsys.readouterr().out.split()[0]
    assert await run_project_import(ns(source_id)) == 0
    out = capsys.readouterr().out
    assert "scan:" in out
    assert "applied: 1" in out


async def test_import_requires_confirmation_without_yes(
    xdg: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    path = vault(tmp_path)
    run_source(
        argparse.Namespace(command="source-add", path=path, name=None, template="obsidian-vault")
    )
    source_id = capsys.readouterr().out.split()[0]
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert await run_project_import(ns(source_id, yes=False)) == 2
    assert "нужен --yes" in capsys.readouterr().err
