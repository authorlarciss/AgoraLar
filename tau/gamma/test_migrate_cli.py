"""CLI миграции скаляров: план и применение (ADR-0044)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from nu.gamma._internal.cli import main


def run_in(cwd: Path, *argv: str) -> int:
    previous = Path.cwd()
    os.chdir(cwd)
    try:
        return main(list(argv))
    finally:
        os.chdir(previous)


def project(tmp_path: Path) -> None:
    (tmp_path / "agoralar.toml").write_text(
        f'store = "sqlite"\ndata = "{tmp_path / "v.sqlite3"}"\n', encoding="utf-8"
    )
    assert run_in(tmp_path, "schema", "add-scalar", "--name", "title") == 0
    assert (
        run_in(tmp_path, "put", "--id", "e1", "--kind", "video", "--scalar", "title=Berserk") == 0
    )


def test_dry_run_does_not_change_schema(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    assert run_in(tmp_path, "migrate", "scalars") == 0
    out = capsys.readouterr().out
    assert "переносов: 1" in out
    assert "dry run" in out
    assert run_in(tmp_path, "schema", "show") == 0
    assert "axis name" not in capsys.readouterr().out


def test_apply_moves_scalar_to_axis(tmp_path: Path) -> None:
    project(tmp_path)
    assert run_in(tmp_path, "migrate", "scalars", "--apply") == 0
    assert run_in(tmp_path, "schema", "show") == 0


def test_custom_map_is_accepted(tmp_path: Path) -> None:
    project(tmp_path)
    assert run_in(tmp_path, "migrate", "scalars", "--map", "title=heading") == 0
    assert run_in(tmp_path, "schema", "show") == 0


def test_bad_map_is_rejected(tmp_path: Path) -> None:
    project(tmp_path)
    with pytest.raises(SystemExit, match="bad --map"):
        run_in(tmp_path, "migrate", "scalars", "--map", "title")


def test_conflict_stops_with_code_two(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "agoralar.toml").write_text(
        f'store = "sqlite"\ndata = "{tmp_path / "v.sqlite3"}"\n', encoding="utf-8"
    )
    assert run_in(tmp_path, "schema", "add-axis", "--name", "name", "--kind", "categorical") == 0
    assert run_in(tmp_path, "schema", "add-scalar", "--name", "title") == 0
    assert run_in(tmp_path, "put", "--id", "e1", "--kind", "video", "--scalar", "title=T") == 0
    assert run_in(tmp_path, "migrate", "scalars", "--apply") == 2
    assert "не text" in capsys.readouterr().err


def test_json_plan_is_printed(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    assert run_in(tmp_path, "migrate", "scalars", "--json") == 0
    out = capsys.readouterr().out
    assert '"axes_to_add"' in out


def test_migrate_ignores_objects_without_scalars(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "agoralar.toml").write_text(
        f'store = "sqlite"\ndata = "{tmp_path / "v.sqlite3"}"\n', encoding="utf-8"
    )
    assert run_in(tmp_path, "put", "--id", "e1", "--kind", "note") == 0
    assert run_in(tmp_path, "migrate", "scalars", "--apply") == 0
    assert "перенесено объектов: 0" in capsys.readouterr().out


def test_migrate_add_axis_failure_stops(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    # ось name уже занята словарём: миграция должна отказать до записи
    assert run_in(tmp_path, "schema", "add-axis", "--name", "name", "--kind", "categorical") == 0
    assert run_in(tmp_path, "migrate", "scalars", "--apply") == 2
