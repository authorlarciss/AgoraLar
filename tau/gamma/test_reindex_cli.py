"""CLI reindex: правки в заметках возвращаются в модель (ADR-0035 §7)."""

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
    assert (
        run_in(tmp_path, "schema", "add-axis", "--name", "tags", "--kind", "categorical", "--multi")
        == 0
    )
    assert run_in(tmp_path, "put", "--id", "n1", "--kind", "note") == 0
    assert run_in(tmp_path, "materialize", "--apply") == 0


def test_reindex_without_notes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "agoralar.toml").write_text(
        f'store = "sqlite"\ndata = "{tmp_path / "v.sqlite3"}"\n', encoding="utf-8"
    )
    assert run_in(tmp_path, "reindex") == 0
    assert "заметок не найдено" in capsys.readouterr().out


def test_reindex_dry_run(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    note = next((tmp_path / "notes").glob("*.md"))
    note.write_text(
        note.read_text(encoding="utf-8").replace("kind: note", "kind: note\nname: Руками"),
        encoding="utf-8",
    )
    assert run_in(tmp_path, "reindex") == 0
    out = capsys.readouterr().out
    assert "обновлений: 1" in out
    assert "dry run" in out


def test_reindex_apply_updates_entity(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    note = next((tmp_path / "notes").glob("*.md"))
    note.write_text(
        note.read_text(encoding="utf-8").replace("kind: note", "kind: note\nname: Руками"),
        encoding="utf-8",
    )
    assert run_in(tmp_path, "reindex", "--apply") == 0
    assert "обновлено объектов: 1" in capsys.readouterr().out


def test_reindex_reports_unknown_and_broken(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project(tmp_path)
    note = next((tmp_path / "notes").glob("*.md"))
    note.write_text(
        "---\nid: 99999999-0000-0000-0000-000000000000\n---\n\n[[Нет--такого]]\n",
        encoding="utf-8",
    )
    assert run_in(tmp_path, "reindex") == 0
    err = capsys.readouterr().err
    assert "без известного id" in err


def test_reindex_apply_link_only(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    assert (
        run_in(
            tmp_path, "schema", "add-axis", "--name", "related", "--kind", "reference", "--multi"
        )
        == 0
    )
    note = next((tmp_path / "notes").glob("*.md"))
    text = note.read_text(encoding="utf-8")
    note.write_text(text + "\n[[Нет--такого]]\n", encoding="utf-8")
    printed = run_in(tmp_path, "reindex", "--apply")
    assert printed in (0, 2)
    assert "битых ссылок: 1" in capsys.readouterr().out
