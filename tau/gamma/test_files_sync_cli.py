"""CLI files sync: петля «файлы → модель → файлы» (ADR-0035 §7)."""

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


def test_dry_run_changes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    assert run_in(tmp_path, "files", "sync") == 0
    out = capsys.readouterr().out
    assert "reindex:" in out
    assert "dry run" in out


def test_apply_pulls_edits_and_writes_back(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project(tmp_path)
    note = next((tmp_path / "notes").glob("*.md"))
    note.write_text(
        note.read_text(encoding="utf-8").replace("kind: note", "kind: note\nname: Руками"),
        encoding="utf-8",
    )
    assert run_in(tmp_path, "files", "sync", "--apply") == 0
    out = capsys.readouterr().out
    assert "обновлений: 1" in out
    assert "materialize:" in out
    assert (tmp_path / "notes" / note.name).is_file()


def test_views_and_blobs_flags(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    assert run_in(tmp_path, "files", "sync", "--apply", "--view", "by-name=name") == 0
    out = capsys.readouterr().out
    assert "медиа" not in out, "без --blobs медиа не выгружаются"
    assert (tmp_path / "views" / "by-name").is_dir()


def test_bad_view_is_rejected(tmp_path: Path) -> None:
    project(tmp_path)
    with pytest.raises(SystemExit, match="bad --view"):
        run_in(tmp_path, "files", "sync", "--apply", "--view", "broken")
