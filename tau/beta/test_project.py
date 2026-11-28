"""Проект как папка: маркер, недавние, состояние приложения (5.4)."""

from __future__ import annotations

from pathlib import Path

import pytest

from nu.psi.contracts.beta import (
    PROJECT_MARKER,
    inspect_project,
    load_recent,
    recent_path,
    remember_project,
    write_marker,
)


@pytest.fixture(autouse=True)
def state_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Состояние приложения — во временном каталоге, не в домашнем."""
    monkeypatch.setenv("AGORALAR_STATE_HOME", str(tmp_path / "state"))
    return tmp_path / "state"


def test_inspect_detects_config_and_marker(tmp_path: Path) -> None:
    plain = inspect_project(tmp_path)
    assert plain.has_config is False and plain.has_marker is False

    (tmp_path / "agoralar.toml").write_text('store = "sqlite"\n', encoding="utf-8")
    project = inspect_project(tmp_path)
    assert project.has_config is True
    assert project.config == tmp_path / "agoralar.toml"


def test_marker_written_only_for_project(tmp_path: Path) -> None:
    assert write_marker(inspect_project(tmp_path)) is None, "без конфига не помечаем"

    (tmp_path / "agoralar.toml").write_text('store = "sqlite"\n', encoding="utf-8")
    marker = write_marker(inspect_project(tmp_path))
    assert marker is not None and marker.name == PROJECT_MARKER
    assert inspect_project(tmp_path).has_marker is True


def test_recent_is_deduped_and_ordered(tmp_path: Path, state_home: Path) -> None:
    first = tmp_path / "a"
    second = tmp_path / "b"
    for path in (first, second):
        path.mkdir()
        (path / "agoralar.toml").write_text('store = "sqlite"\n', encoding="utf-8")

    remember_project(first)
    remember_project(second)
    assert load_recent() == [str(second.resolve()), str(first.resolve())]

    remember_project(first)
    assert load_recent() == [str(first.resolve()), str(second.resolve())], "свежий — первым"
    assert recent_path().is_file()


def test_broken_recent_file_is_ignored(tmp_path: Path, state_home: Path) -> None:
    path = recent_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json", encoding="utf-8")
    assert load_recent() == []
