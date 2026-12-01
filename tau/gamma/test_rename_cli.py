"""CLI rename: имя, файл и ссылки (ADR-0036)."""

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
    assert run_in(tmp_path, "schema", "add-axis", "--name", "name", "--kind", "text") == 0
    assert run_in(tmp_path, "put", "--id", "n1", "--kind", "note") == 0
    assert run_in(tmp_path, "materialize", "--apply") == 0


def test_unknown_object(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "agoralar.toml").write_text(
        f'store = "sqlite"\ndata = "{tmp_path / "v.sqlite3"}"\n', encoding="utf-8"
    )
    assert run_in(tmp_path, "rename", "--id", "missing", "--name", "X") == 2
    assert "не найден" in capsys.readouterr().err


def test_dry_run_shows_plan(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    assert run_in(tmp_path, "rename", "--id", "n1", "--name", "Новое") == 0
    out = capsys.readouterr().out
    assert "→" in out
    assert "dry run" in out


def test_apply_renames_file_and_model(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    before = list((tmp_path / "notes").glob("*.md"))
    assert before
    assert run_in(tmp_path, "rename", "--id", "n1", "--name", "Новое", "--apply") == 0
    assert "переименовано" in capsys.readouterr().out
    after = list((tmp_path / "notes").glob("*.md"))
    assert after and "Новое" in after[0].name


def test_aliases_axis_is_added_on_demand(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project(tmp_path)
    assert run_in(tmp_path, "rename", "--id", "n1", "--name", "Новое", "--apply") == 0
    capsys.readouterr()
    assert run_in(tmp_path, "schema", "show") == 0
    assert "axis aliases" in capsys.readouterr().out
