"""Реестр источников и технический id (ADR-0046)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from nu.beta.public.projects import (
    SCHEMA_VERSION,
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


def test_schema_version_is_three(xdg: Path, tmp_path: Path) -> None:
    registry = SourceRegistry()
    registry.add(folder(tmp_path, "arch"))
    assert SCHEMA_VERSION == 3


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
