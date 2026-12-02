"""Реестр источников и технический id (ADR-0046)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from nu.beta.public.projects import (
    SCHEMA_VERSION,
    ProjectRegistry,
    SourceRegistry,
    make_id,
    source_cache_dir,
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


def test_make_id_is_technical_and_keeps_name_separate() -> None:
    """id = slug-дата-хвост; имя проекта в него не «зашивается» навсегда."""
    stamp = datetime(2026, 12, 2, tzinfo=UTC)
    assert make_id("Мой Архив!", stamp=stamp, token="9fbb") == "мой-архив-20261202-9fbb"
    assert make_id("My Archive", stamp=stamp, token="0000") == "my-archive-20261202-0000"


def test_make_id_falls_back_and_truncates() -> None:
    stamp = datetime(2026, 1, 2, tzinfo=UTC)
    assert make_id("   ", stamp=stamp, token="aaaa") == "project-20260102-aaaa"
    assert make_id("***", stamp=stamp, token="bbbb") == "project-20260102-bbbb"
    long = make_id("x" * 40, stamp=stamp, token="cccc")
    assert long == "x" * 24 + "-20260102-cccc"


def test_ids_differ_for_same_name(xdg: Path, tmp_path: Path) -> None:
    """Одинаковые имена папок дают разные id: id не зависит от имени."""
    registry = SourceRegistry()
    first = registry.add(folder(tmp_path, "arch"))
    second = registry.add(folder(tmp_path, "arch2"), name="arch")
    assert first.id != second.id
    assert first.name == "arch"
    assert second.name == "arch"


def test_schema_version_is_four(xdg: Path, tmp_path: Path) -> None:
    registry = SourceRegistry()
    registry.add(folder(tmp_path, "arch"))
    assert SCHEMA_VERSION == 4


def test_migration_makes_path_nullable(xdg: Path) -> None:
    """Реестр v3 знал только внешние проекты: путь был обязателен."""
    import sqlite3

    from nu.beta.public.projects import registry_path

    path = registry_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    connection.execute("INSERT INTO meta VALUES ('version', '3')")
    connection.execute(
        "CREATE TABLE projects (id TEXT PRIMARY KEY, path TEXT NOT NULL UNIQUE, "
        "name TEXT NOT NULL, last_opened TEXT, imported_from TEXT, source_id TEXT, "
        "kind TEXT NOT NULL DEFAULT 'external')"
    )
    connection.execute("INSERT INTO projects (id, path, name) VALUES ('p1', '/tmp/x', 'old')")
    connection.commit()
    connection.close()

    from nu.beta.public.projects import ProjectRegistry

    registry = ProjectRegistry()
    assert registry.version == 4
    record = registry.get("p1")
    assert record is not None
    assert record.kind == "external"
    internal = registry.create_project("новый")
    assert internal.kind == "internal"
    assert internal.path is None


def test_add_list_get_by_path(xdg: Path, tmp_path: Path) -> None:
    registry = SourceRegistry()
    source = registry.add(folder(tmp_path, "arch"))
    assert source.path.is_dir()
    assert source.exists
    assert registry.get(source.id) == source
    assert registry.by_path(source.path) == source
    assert [item.id for item in registry.list()] == [source.id]
    assert registry.get("missing") is None
    assert registry.by_path(tmp_path / "nowhere") is None


def test_add_missing_directory_is_an_error(xdg: Path, tmp_path: Path) -> None:
    registry = SourceRegistry()
    with pytest.raises(ValueError, match="does not exist"):
        registry.add(tmp_path / "absent")


def test_add_twice_keeps_id_and_updates_profile(xdg: Path, tmp_path: Path) -> None:
    """Повторный путь — та же запись: источник не дублируется."""
    registry = SourceRegistry()
    path = folder(tmp_path, "arch")
    first = registry.add(path, profile="[source_profile]\nname = 'a'")
    again = registry.add(path, profile="[source_profile]\nname = 'b'")
    assert again.id == first.id
    assert again.profile is not None and "name = 'b'" in again.profile
    assert len(registry.list()) == 1


def test_template_is_stored_and_kept(xdg: Path, tmp_path: Path) -> None:
    """Шаблон осей — часть записи источника: без него источник не просканировать."""
    registry = SourceRegistry()
    source = registry.add(folder(tmp_path, "arch"), template="obsidian-vault")
    assert source.template == "obsidian-vault"
    again = registry.add(source.path)
    assert again.template == "obsidian-vault"


def test_profile_is_optional_and_preserved(xdg: Path, tmp_path: Path) -> None:
    registry = SourceRegistry()
    source = registry.add(folder(tmp_path, "arch"), profile=None)
    assert source.profile is None
    updated = registry.touch(source.id)
    assert updated is not None
    assert updated.last_opened is not None


def test_mark_scan_sets_timestamps(xdg: Path, tmp_path: Path) -> None:
    registry = SourceRegistry()
    source = registry.add(folder(tmp_path, "arch"))
    scanned = registry.mark_scan(source.id, stamp="2026-12-02T00:00:00+00:00")
    assert scanned is not None
    assert scanned.last_scan == "2026-12-02T00:00:00+00:00"
    assert registry.mark_scan("missing") is None


def test_remove_keeps_cache_by_default(xdg: Path, tmp_path: Path) -> None:
    """«Убрать из реестра» ≠ «удалить кэш»: это разные операции."""
    registry = SourceRegistry()
    source = registry.add(folder(tmp_path, "arch"))
    cache = source_cache_dir(source.id)
    cache.mkdir(parents=True)
    removed = registry.remove(source.id)
    assert removed.id == source.id
    assert cache.is_dir()
    assert registry.get(source.id) is None


def test_remove_with_cache(xdg: Path, tmp_path: Path) -> None:
    registry = SourceRegistry()
    source = registry.add(folder(tmp_path, "arch"))
    cache = source_cache_dir(source.id)
    cache.mkdir(parents=True)
    registry.remove(source.id, delete_cache=True)
    assert not cache.exists()


def test_remove_unknown_source(xdg: Path) -> None:
    with pytest.raises(ValueError, match="unknown source"):
        SourceRegistry().remove("missing")


def test_cache_dir_is_outside_data(xdg: Path, tmp_path: Path) -> None:
    """Индекс источника — кэш: удаляем без потери данных (ADR-0046 §3)."""
    registry = SourceRegistry()
    source = registry.add(folder(tmp_path, "arch"))
    assert source.cache_dir == xdg / "cache" / "sources" / source.id
    assert str(source.cache_dir).startswith(str(xdg))


def test_roots_follow_xdg(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """XDG-переменные — второй источник путей (первый — AGORALAR_*)."""
    monkeypatch.delenv("AGORALAR_DATA_HOME", raising=False)
    monkeypatch.delenv("AGORALAR_CONFIG_HOME", raising=False)
    monkeypatch.delenv("AGORALAR_CACHE_HOME", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "d"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "c"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "k"))
    from nu.beta.public.projects import config_root, data_root

    assert data_root() == tmp_path / "d" / "agoralar"
    assert config_root() == tmp_path / "c" / "agoralar"
    assert source_cache_dir("x").parent == tmp_path / "k" / "agoralar" / "sources"


def test_roots_fall_back_to_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in (
        "AGORALAR_DATA_HOME",
        "AGORALAR_CONFIG_HOME",
        "AGORALAR_CACHE_HOME",
        "XDG_DATA_HOME",
        "XDG_CONFIG_HOME",
        "XDG_CACHE_HOME",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    from nu.beta.public.projects import config_root, data_root

    assert data_root() == tmp_path / ".local" / "share" / "agoralar"
    assert config_root() == tmp_path / ".config" / "agoralar"


def test_stored_counts_handles_missing_and_broken(xdg: Path, tmp_path: Path) -> None:
    """Отчёт не должен падать на битом сторе: лучше «?», чем трейсбек."""
    from nu.beta.public.projects import stored_counts

    assert stored_counts(tmp_path / "absent.sqlite3") == {}

    database = tmp_path / "store.sqlite3"
    import sqlite3

    connection = sqlite3.connect(database)
    connection.execute("CREATE TABLE entities (id TEXT, doc TEXT, deleted INTEGER)")
    connection.execute("INSERT INTO entities VALUES ('a', 'not json', 0)")
    connection.execute("INSERT INTO entities VALUES ('b', '{\"kind\": \"note\"}', 0)")
    connection.execute("INSERT INTO entities VALUES ('c', '{\"kind\": \"note\"}', 1)")
    connection.commit()
    connection.close()
    assert stored_counts(database) == {"?": 1, "note": 1}


def test_internal_project_exists_by_data_dir(xdg: Path, tmp_path: Path) -> None:
    """У импортированного проекта «на месте» = есть данные, а не папка-архив."""
    from nu.beta.public.projects import ProjectRecord

    record = ProjectRecord(
        id="p-1", path=tmp_path / "gone", name="p", last_opened=None, kind="internal"
    )
    assert not record.exists
    record.data_dir.mkdir(parents=True)
    assert record.exists


def test_import_requires_scanned_source(xdg: Path, tmp_path: Path) -> None:
    from nu.beta.public.projects import import_source

    registry = SourceRegistry()
    source = registry.add(folder(tmp_path, "arch"), template="obsidian-vault")
    projects = ProjectRegistry()
    with pytest.raises(ValueError, match="not scanned"):
        import_source(projects, source)


def test_import_refuses_without_space(
    xdg: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from nu.beta.public.projects import import_source

    registry = SourceRegistry()
    source = registry.add(folder(tmp_path, "arch"), template="obsidian-vault")
    source.cache_dir.mkdir(parents=True)
    (source.cache_dir / "vault.sqlite3").write_bytes(b"x" * 1024)
    monkeypatch.setattr(
        "nu.beta.public.projects.shutil.disk_usage",
        lambda _path: type("Usage", (), {"free": 0, "total": 0, "used": 0})(),
    )
    with pytest.raises(ValueError, match="not enough space"):
        import_source(ProjectRegistry(), source)


def test_import_without_template_keeps_internal_mode(xdg: Path, tmp_path: Path) -> None:
    """Источник без шаблона тоже импортируется: профиль просто не задан."""
    from nu.beta.public.projects import ProjectRegistry, import_source

    registry = SourceRegistry()
    source = registry.add(folder(tmp_path, "arch"))
    source.cache_dir.mkdir(parents=True)
    (source.cache_dir / "vault.sqlite3").write_bytes(b"")
    record = import_source(ProjectRegistry(), source)
    assert record.kind == "internal"
    assert record.imported_from == str(source.path)
    assert record.source_id == source.id
    assert 'mode = "internal"' in (record.data_dir / "project.toml").read_text(encoding="utf-8")
