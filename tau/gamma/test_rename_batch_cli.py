"""CLI rename --map: переименование пачкой по файлу-карте (ADR-0036)."""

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
    for entity_id in ("n1", "n2"):
        assert run_in(tmp_path, "put", "--id", entity_id, "--kind", "note") == 0
    assert run_in(tmp_path, "materialize", "--apply") == 0


def write_map(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "rename.tsv"
    path.write_text(text, encoding="utf-8")
    return path


def test_dry_run_counts(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    path = write_map(tmp_path, "n1\tПервое\nn2\tВторое\n")
    assert run_in(tmp_path, "rename", "--map", str(path)) == 0
    out = capsys.readouterr().out
    assert "переименований: 2" in out
    assert "dry run" in out


def test_apply_renames_both(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    path = write_map(tmp_path, "n1\tПервое\nn2=Второе\n")
    assert run_in(tmp_path, "rename", "--map", str(path), "--apply") == 0
    assert "переименовано объектов: 2" in capsys.readouterr().out
    names = sorted(item.name for item in (tmp_path / "notes").glob("*.md"))
    assert all(name.split("--")[0] in {"Первое", "Второе"} for name in names)


def test_missing_entity_is_reported(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    path = write_map(tmp_path, "nope\tЧто-то\n")
    assert run_in(tmp_path, "rename", "--map", str(path)) == 2
    assert "не найден" in capsys.readouterr().err


def test_broken_map_line_is_rejected(tmp_path: Path) -> None:
    project(tmp_path)
    path = write_map(tmp_path, "просто строка\n")
    with pytest.raises(SystemExit, match="id<TAB>имя"):
        run_in(tmp_path, "rename", "--map", str(path))


def test_missing_id_and_name_needs_map(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    assert run_in(tmp_path, "rename") == 2
    assert "--map" in capsys.readouterr().err


def test_alias_axis_added_for_batch(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    path = write_map(tmp_path, "n1\tПервое\n")
    assert run_in(tmp_path, "rename", "--map", str(path), "--apply") == 0
    capsys.readouterr()
    assert run_in(tmp_path, "schema", "show") == 0
    assert "axis aliases" in capsys.readouterr().out


def test_empty_map_is_rejected(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    path = write_map(tmp_path, "# только комментарий\n\n")
    assert run_in(tmp_path, "rename", "--map", str(path)) == 2
    assert "карта переименований пуста" in capsys.readouterr().err


def test_ambiguous_name_is_reported(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Имя, занятое другой заметкой, попадает в отчёт (ADR-0036 §7)."""
    project(tmp_path)
    (tmp_path / "notes" / "Занято--ffffffff.md").write_text(
        "---\nid: ffffffff-0000-0000-0000-000000000000\nname: Занято\n---\n",
        encoding="utf-8",
    )
    path = write_map(tmp_path, "n1\tЗанято\n")
    run_in(tmp_path, "rename", "--map", str(path))
    assert "уже встречается" in capsys.readouterr().err
