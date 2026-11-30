"""Обход дерева для отчётов: пути, фильтры, служебные каталоги."""

from __future__ import annotations

from pathlib import Path

from nu.iota.public.walk import iter_files


def make_tree(root: Path) -> None:
    (root / "notes" / "sub").mkdir(parents=True)
    (root / ".obsidian").mkdir()
    (root / "notes" / "a.md").write_text("a", encoding="utf-8")
    (root / "notes" / "sub" / "b.md").write_text("b", encoding="utf-8")
    (root / "notes" / "c.txt").write_text("c", encoding="utf-8")
    (root / ".obsidian" / "workspace.json").write_text("{}", encoding="utf-8")


def test_paths_are_relative_and_sorted(tmp_path: Path) -> None:
    make_tree(tmp_path)
    assert list(iter_files(tmp_path)) == [
        "notes/a.md",
        "notes/c.txt",
        "notes/sub/b.md",
    ], "служебные каталоги пропускаются по умолчанию"


def test_suffixes_filter(tmp_path: Path) -> None:
    make_tree(tmp_path)
    assert list(iter_files(tmp_path, suffixes=[".md"])) == ["notes/a.md", "notes/sub/b.md"]


def test_service_dirs_are_skipped(tmp_path: Path) -> None:
    make_tree(tmp_path)
    assert ".obsidian/workspace.json" not in list(iter_files(tmp_path, skip_dirs=[".obsidian"]))
