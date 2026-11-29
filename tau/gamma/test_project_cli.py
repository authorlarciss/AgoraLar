"""CLI реестра проектов: add/list/show/remove/relink (ADR-0029)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from nu.gamma._internal.cli import main


@pytest.fixture
def xdg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    monkeypatch.setenv("AGORALAR_DATA_HOME", str(home / "data"))
    return home


def folder(tmp_path: Path, name: str) -> Path:
    target = tmp_path / name
    target.mkdir()
    (target / "note.md").write_text("x", encoding="utf-8")
    return target


def project_ids(home: Path) -> list[str]:
    import sqlite3

    with sqlite3.connect(home / "data" / "registry.sqlite") as connection:
        rows = connection.execute("SELECT id FROM projects ORDER BY name").fetchall()
    return [str(row[0]) for row in rows]


def test_add_list_show_and_remove(
    xdg: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    notes = folder(tmp_path, "notes")
    assert main(["project", "add", str(notes)]) == 0
    line = capsys.readouterr().out.strip()
    project_id, path = line.split(" ", 1)
    assert path == str(notes.resolve())
    assert sorted(item.name for item in notes.iterdir()) == ["note.md"], "архив чистый"

    assert main(["project", "list", "--json"]) == 0
    listing = json.loads(capsys.readouterr().out)
    assert listing[0]["id"] == project_id and listing[0]["exists"] is True

    assert main(["project", "show", project_id]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["path"] == str(notes.resolve())

    assert main(["project", "remove", project_id]) == 0
    assert "данные сохранены" in capsys.readouterr().out
    assert project_ids(xdg) == []


def test_relink_and_missing_state(
    xdg: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    notes = folder(tmp_path, "notes")
    assert main(["project", "add", str(notes)]) == 0
    project_id = capsys.readouterr().out.split()[0]

    moved = tmp_path / "moved"
    notes.rename(moved)
    assert main(["project", "list"]) == 0
    assert "недоступен" in capsys.readouterr().out

    assert main(["project", "relink", project_id, str(moved)]) == 0
    assert "relinked" in capsys.readouterr().out
    assert main(["project", "list"]) == 0
    assert "недоступен" not in capsys.readouterr().out


def test_remove_with_data(xdg: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    notes = folder(tmp_path, "notes")
    assert main(["project", "add", str(notes)]) == 0
    project_id = capsys.readouterr().out.split()[0]
    data_dir = xdg / "data" / "projects" / project_id
    assert data_dir.is_dir()

    assert main(["project", "remove", project_id, "--delete-data"]) == 0
    assert "данные удалены" in capsys.readouterr().out
    assert not data_dir.exists()


def test_unknown_project_is_reported(xdg: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["project", "show", "nope"]) == 1
    assert "not found" in capsys.readouterr().err
    assert main(["project", "relink", "nope", "/tmp"]) == 2
    assert "unknown project" in capsys.readouterr().err


def test_serve_project_uses_registry_data(
    xdg: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from nu.gamma._internal.commands import dispatch
    from nu.psi.contracts.alpha import Config
    from nu.psi.product import Product

    notes = folder(tmp_path, "notes")
    assert main(["project", "add", str(notes)]) == 0
    project_id = capsys.readouterr().out.split()[0]
    captured: dict[str, object] = {}

    async def fake_serve(args: object, product: Product, config: Config) -> int:
        captured["base"] = product.base
        captured["store"] = product.store
        captured["config"] = config
        return 0

    monkeypatch.setattr(dispatch, "run_serve", fake_serve)
    assert main(["serve", "--project", project_id, "--port", "0"]) == 0
    assert captured["base"] == notes.resolve()
    assert captured["store"] == "sqlite"
    config = captured["config"]
    assert isinstance(config, Config)
    assert config.plugins["filesystem"]["root"] == str(notes.resolve())
