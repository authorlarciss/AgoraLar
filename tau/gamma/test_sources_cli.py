"""CLI реестра источников (ADR-0046): add/list/show/remove."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

from nu.gamma._internal.commands.sources import run_source, run_source_scan


@pytest.fixture
def xdg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    monkeypatch.setenv("AGORALAR_DATA_HOME", str(home / "data"))
    monkeypatch.setenv("AGORALAR_CONFIG_HOME", str(home / "config"))
    monkeypatch.setenv("AGORALAR_CACHE_HOME", str(home / "cache"))
    return home


def folder(tmp_path: Path, name: str) -> Path:
    target = tmp_path / name
    target.mkdir()
    (target / "note.md").write_text("content", encoding="utf-8")
    return target


def args(**kwargs: object) -> argparse.Namespace:
    base: dict[str, object] = {
        "command": "source-list",
        "path": None,
        "name": None,
        "id": None,
        "json": False,
        "delete_cache": False,
        "template": None,
    }
    base.update(kwargs)
    return argparse.Namespace(**base)


def test_add_and_list(xdg: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = folder(tmp_path, "arch")
    assert run_source(args(command="source-add", path=path)) == 0
    out = capsys.readouterr().out.strip().split()
    assert out[-1] == str(path)
    source_id = out[0]
    assert source_id.startswith("arch-")

    assert run_source(args(command="source-list")) == 0
    assert source_id in capsys.readouterr().out


def test_list_json(xdg: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = folder(tmp_path, "arch")
    run_source(args(command="source-add", path=path, name="Мой архив"))
    capsys.readouterr()
    assert run_source(args(command="source-list", json=True)) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["name"] == "Мой архив"
    assert payload[0]["path"] == str(path)
    assert payload[0]["exists"] is True
    assert payload[0]["cache_dir"].endswith(payload[0]["id"])


def test_show_and_missing(xdg: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = folder(tmp_path, "arch")
    run_source(args(command="source-add", path=path))
    source_id = capsys.readouterr().out.split()[0]

    assert run_source(args(command="source-show", id=source_id)) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["id"] == source_id
    assert payload["profile"] is None

    assert run_source(args(command="source-show", id="missing")) == 1
    assert "not found" in capsys.readouterr().err


def test_add_reports_missing_directory(
    xdg: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_source(args(command="source-add", path=tmp_path / "absent")) == 2
    assert "does not exist" in capsys.readouterr().err


def test_remove_keeps_and_deletes_cache(
    xdg: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = folder(tmp_path, "arch")
    run_source(args(command="source-add", path=path))
    source_id = capsys.readouterr().out.split()[0]
    cache = xdg / "cache" / "sources" / source_id
    cache.mkdir(parents=True)

    assert run_source(args(command="source-remove", id=source_id)) == 0
    assert "кэш сохранён" in capsys.readouterr().out
    assert cache.is_dir()

    run_source(args(command="source-add", path=path))
    again = capsys.readouterr().out.split()[0]
    cache = xdg / "cache" / "sources" / again
    cache.mkdir(parents=True)
    assert run_source(args(command="source-remove", id=again, delete_cache=True)) == 0
    assert "кэш удалён" in capsys.readouterr().out
    assert not cache.exists()


def test_remove_unknown(xdg: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run_source(args(command="source-remove", id="missing")) == 2
    assert "unknown source" in capsys.readouterr().err


def vault(tmp_path: Path, name: str = "vault") -> Path:
    root = tmp_path / name
    root.mkdir()
    (root / "Первая.md").write_text("# Первая\n\ntext\n", encoding="utf-8")
    return root


async def test_scan_reports_and_fills_cache(
    xdg: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Скан: схема из шаблона, модель в кэш, папка источника не тронута."""
    path = vault(tmp_path)
    run_source(args(command="source-add", path=path, template="obsidian-vault"))
    source_id = capsys.readouterr().out.split()[0]

    assert await run_source_scan(args(command="source-scan", id=source_id)) == 0
    out = capsys.readouterr().out
    assert "scanned: 1" in out
    assert "applied: 1" in out
    cache = xdg / "cache" / "sources" / source_id
    assert (cache / "vault.sqlite3").is_file()
    assert (cache / "sync.json").is_file()
    assert sorted(p.name for p in path.iterdir()) == ["Первая.md"]

    assert await run_source_scan(args(command="source-scan", id=source_id)) == 0
    out = capsys.readouterr().out
    assert "applied: 0" in out


async def test_scan_without_template_is_refused(
    xdg: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = vault(tmp_path)
    run_source(args(command="source-add", path=path))
    source_id = capsys.readouterr().out.split()[0]
    assert await run_source_scan(args(command="source-scan", id=source_id)) == 2
    assert "нет шаблона" in capsys.readouterr().err


async def test_scan_missing_and_absent(
    xdg: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert await run_source_scan(args(command="source-scan", id="missing")) == 1
    assert "not found" in capsys.readouterr().err

    path = vault(tmp_path)
    run_source(args(command="source-add", path=path, template="obsidian-vault"))
    source_id = capsys.readouterr().out.split()[0]
    for item in path.iterdir():
        item.unlink()
    path.rmdir()
    assert await run_source_scan(args(command="source-scan", id=source_id)) == 2
    assert "недоступна" in capsys.readouterr().err
