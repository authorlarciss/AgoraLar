"""Переименование и опциональная синхронизация проекта (ADR-0046 §2, §5)."""

from __future__ import annotations

import argparse
from pathlib import Path

import pytest

from nu.gamma._internal.commands.projects import run_project, run_project_import, run_project_sync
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
    (root / "Первая.md").write_text("# Первая\n", encoding="utf-8")
    return root


def add_source(path: Path, template: str | None = "obsidian-vault") -> None:
    run_source(argparse.Namespace(command="source-add", path=path, name=None, template=template))


async def make_project(capsys: pytest.CaptureFixture[str], path: Path) -> str:
    add_source(path)
    source_id = capsys.readouterr().out.split()[0]
    assert (
        await run_project_import(argparse.Namespace(source_id=source_id, name="Архив", yes=True))
        == 0
    )
    out = capsys.readouterr().out
    return out.split("project ")[1].split()[0]


def test_rename_keeps_id_and_updates_settings(
    xdg: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import asyncio

    project_id = asyncio.run(make_project(capsys, vault(tmp_path)))
    assert run_project(argparse.Namespace(command="project-rename", id=project_id, name="Дом")) == 0
    out = capsys.readouterr().out
    assert f"renamed {project_id} -> Дом" in out
    assert project_id in out

    assert run_project(argparse.Namespace(command="project-show", id=project_id)) == 0
    import json

    payload = json.loads(capsys.readouterr().out)
    assert payload["id"] == project_id
    assert payload["name"] == "Дом"
    settings = Path(payload["data_dir"]) / "project.toml"
    assert 'name = "Дом"' in settings.read_text(encoding="utf-8")


def test_rename_warns_about_duplicate_name(
    xdg: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import asyncio

    first = asyncio.run(make_project(capsys, vault(tmp_path)))
    other = tmp_path / "second"
    other.mkdir()
    (other / "n.md").write_text("# n\n", encoding="utf-8")
    second = asyncio.run(make_project(capsys, other))

    assert run_project(argparse.Namespace(command="project-rename", id=second, name="Архив")) == 0
    assert "уже занято" in capsys.readouterr().err
    assert run_project(argparse.Namespace(command="project-rename", id=first, name="  ")) == 2


async def test_sync_is_option_and_needs_apply(
    xdg: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = vault(tmp_path)
    project_id = await make_project(capsys, path)
    (path / "Вторая.md").write_text("# Вторая\n", encoding="utf-8")

    assert await run_project_sync(argparse.Namespace(id=project_id, apply=False)) == 0
    out = capsys.readouterr()
    assert "dry run" in out.out
    assert "перезапишет модель проекта" in out.err

    assert await run_project_sync(argparse.Namespace(id=project_id, apply=True)) == 0
    assert "applied: 1" in capsys.readouterr().out


async def test_sync_rejects_unknown_and_external(
    xdg: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert await run_project_sync(argparse.Namespace(id="missing", apply=False)) == 1
    assert "not found" in capsys.readouterr().err

    external = run_project(
        argparse.Namespace(command="project-add", path=vault(tmp_path), name=None)
    )
    assert external == 0
    capsys.readouterr()
    from nu.beta.public.projects import ProjectRegistry

    external_id = ProjectRegistry().list()[0].id
    assert await run_project_sync(argparse.Namespace(id=external_id, apply=False)) == 2
    assert "только импортированному" in capsys.readouterr().err


async def test_sync_reports_missing_source_and_profile(
    xdg: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    path = vault(tmp_path)
    project_id = await make_project(capsys, path)

    moved = tmp_path / "moved"
    path.rename(moved)
    assert await run_project_sync(argparse.Namespace(id=project_id, apply=False)) == 2
    assert "недоступна" in capsys.readouterr().err

    moved.rename(path)
    from nu.beta.public.projects import ProjectRegistry

    record = ProjectRegistry().get(project_id)
    assert record is not None
    settings_file = record.data_dir / "project.toml"
    settings_file.write_text('[project]\nname = "Архив"\nmode = "internal"\n', encoding="utf-8")
    assert await run_project_sync(argparse.Namespace(id=project_id, apply=False)) == 2
    assert "нет профиля источника" in capsys.readouterr().err
