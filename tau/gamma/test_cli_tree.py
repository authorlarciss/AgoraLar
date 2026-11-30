"""CLI `tree analyze`: отчёт о структуре без записи (ADR-0041)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from nu.gamma._internal.cli import main


def make_tree(root: Path) -> None:
    for name in ("alpha", "beta"):
        folder = root / "Notes" / "Characters" / name
        folder.mkdir(parents=True)
        (folder / "note.md").write_text("x", encoding="utf-8")
    (root / "Notes" / ".obsidian").mkdir()
    (root / "Notes" / ".obsidian" / "workspace.json").write_text("{}", encoding="utf-8")


def test_report_is_printed(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    make_tree(tmp_path)
    assert main(["tree", "analyze", "--root", str(tmp_path), "--suffixes", ".md"]) == 0
    out = capsys.readouterr().out
    assert "объектов: 2" in out
    assert "глубины: 3 ур.: 2" in out
    assert "alpha, beta" in out, "видно значения уровня, а не только счётчик"
    assert "решение о разметке — за человеком" in out


def test_json_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    make_tree(tmp_path)
    assert main(["tree", "analyze", "--root", str(tmp_path), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["objects"] == 2
    assert data["depth_histogram"] == {"3": 2}
    assert data["zones"][0]["levels"][2]["top"] == ["alpha", "beta"]


def test_missing_root_is_an_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["tree", "analyze", "--root", str(tmp_path / "nope")]) == 2
    assert "не каталог" in capsys.readouterr().err
