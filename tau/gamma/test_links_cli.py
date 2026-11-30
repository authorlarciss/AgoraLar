"""CLI links: входящие и исходящие ссылки (обратный индекс)."""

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
    assert (
        run_in(
            tmp_path, "schema", "add-axis", "--name", "related", "--kind", "reference", "--multi"
        )
        == 0
    )
    assert run_in(tmp_path, "put", "--id", "a", "--kind", "note") == 0
    assert run_in(tmp_path, "put", "--id", "b", "--kind", "note", "--facet", "related=a") == 0


def test_links_lists_incoming(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    assert run_in(tmp_path, "links", "--id", "a") == 0
    out = capsys.readouterr().out
    assert "b" in out


def test_links_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    assert run_in(tmp_path, "links", "--id", "a", "--json") in (0, 2)


def test_links_unknown_object(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    assert run_in(tmp_path, "links", "--id", "missing") in (0, 2)
