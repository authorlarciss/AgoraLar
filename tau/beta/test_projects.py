"""Реестр проектов и XDG-каталоги: данные вне архива (ADR-0029)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from nu.beta.public.projects import (
    ProjectRegistry,
    cache_root,
    config_root,
    data_root,
    project_data_dir,
    registry_path,
)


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


def test_xdg_roots_are_overridable(xdg: Path) -> None:
    assert data_root() == xdg / "data"
    assert config_root() == xdg / "config"
    assert cache_root() == xdg / "cache"
    assert registry_path() == xdg / "data" / "registry.sqlite"


def test_add_deduplicates_and_keeps_archive_clean(xdg: Path, tmp_path: Path) -> None:
    registry = ProjectRegistry()
    target = folder(tmp_path, "notes")

    record = registry.add(target)
    again = registry.add(target)
    assert record.id == again.id
    items = registry.list()
    assert len(items) == 1
    assert items[0].id == record.id
    assert items[0].path == record.path
    assert record.exists and record.data_dir.is_dir()
    assert sorted(item.name for item in target.iterdir()) == ["note.md"], (
        "в папке проекта продукт не создаёт файлов"
    )


def test_list_is_ordered_by_last_opened(xdg: Path, tmp_path: Path) -> None:
    registry = ProjectRegistry()
    first = registry.add(folder(tmp_path, "one"))
    second = registry.add(folder(tmp_path, "two"))
    registry.touch(first.id)

    ids = [record.id for record in registry.list()]
    assert ids == [first.id, second.id]


def test_by_path_and_missing_folder(xdg: Path, tmp_path: Path) -> None:
    registry = ProjectRegistry()
    target = folder(tmp_path, "notes")
    record = registry.add(target)
    assert registry.by_path(target) == record

    shutil.rmtree(target)
    stored = registry.get(record.id)
    assert stored is not None and not stored.exists


def test_relink_keeps_id_and_data(xdg: Path, tmp_path: Path) -> None:
    registry = ProjectRegistry()
    target = folder(tmp_path, "notes")
    record = registry.add(target)
    (record.data_dir / "marker").write_text("data", encoding="utf-8")

    moved = tmp_path / "moved"
    target.rename(moved)
    updated = registry.relink(record.id, moved)

    assert updated.id == record.id and updated.path == moved.resolve()
    assert updated.data_dir == record.data_dir
    assert (updated.data_dir / "marker").read_text(encoding="utf-8") == "data"


def test_relink_rejects_other_projects_folder(xdg: Path, tmp_path: Path) -> None:
    registry = ProjectRegistry()
    first = registry.add(folder(tmp_path, "one"))
    registry.add(folder(tmp_path, "two"))
    with pytest.raises(ValueError, match="already linked"):
        registry.relink(first.id, tmp_path / "two")


def test_remove_keeps_data_until_asked(xdg: Path, tmp_path: Path) -> None:
    registry = ProjectRegistry()
    record = registry.add(folder(tmp_path, "notes"))

    registry.remove(record.id)
    assert registry.get(record.id) is None
    assert record.data_dir.is_dir(), "по умолчанию данные не трогаем"

    other = registry.add(folder(tmp_path, "other"))
    registry.remove(other.id, delete_data=True)
    assert not project_data_dir(other.id).exists()


def test_add_rejects_missing_directory(xdg: Path) -> None:
    registry = ProjectRegistry()
    with pytest.raises(ValueError, match="does not exist"):
        registry.add("/nope/never")


def test_settings_and_schema_version(xdg: Path) -> None:
    registry = ProjectRegistry()
    assert registry.version == 4
    registry.set_setting("store", "sqlite")
    assert registry.settings() == {"store": "sqlite"}
    with pytest.raises(ValueError, match="managed by migrations"):
        registry.set_setting("version", "5")


def test_custom_registry_path_is_isolated(xdg: Path, tmp_path: Path) -> None:
    custom = ProjectRegistry(tmp_path / "custom.sqlite")
    default = ProjectRegistry()
    custom.add(folder(tmp_path, "one"))
    assert default.list() == ()


def test_project_add_creates_layout_and_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Добавление проекта создаёт данные приложения: структуру и project.toml."""
    from nu.beta.public.projects import ProjectRegistry
    from nu.beta.public.settings import load_settings

    monkeypatch.setenv("AGORALAR_DATA_HOME", str(tmp_path / "data"))
    (tmp_path / "arch").mkdir()
    registry = ProjectRegistry()
    record = registry.add(tmp_path / "arch", name="Архив")
    assert (record.data_dir / "project.toml").is_file()
    assert (record.data_dir / "notes").is_dir()
    settings = load_settings(record.data_dir)
    assert settings.name == "Архив"
    assert settings.mode == "internal"
