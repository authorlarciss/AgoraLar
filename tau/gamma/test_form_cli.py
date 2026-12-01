"""CLI form: генерация формы и проверка значений (ADR-0037)."""

from __future__ import annotations

import json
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
    assert run_in(tmp_path, "schema", "add-axis", "--name", "created", "--kind", "date") == 0


def test_form_lists_fields(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    assert run_in(tmp_path, "form", "--required", "name") == 0
    out = capsys.readouterr().out
    assert "полей 2" in out
    assert "name: text *" in out
    assert "created: date" in out


def test_form_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    capsys.readouterr()
    assert run_in(tmp_path, "form", "--json") == 0
    out = capsys.readouterr().out
    data = json.loads(out[out.index("{") :])
    assert data["fields"][0]["name"] == "name"


def test_check_ok(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    assert (
        run_in(
            tmp_path,
            "form",
            "--required",
            "name",
            "--check",
            "name=Berserk",
            "--check",
            "created=2025-01-29",
        )
        == 0
    )
    assert "поля в порядке" in capsys.readouterr().out


def test_check_reports_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    assert run_in(tmp_path, "form", "--required", "name", "--check", "created=вчера") == 2
    err = capsys.readouterr().err
    assert "обязательное поле" in err
    assert "ожидается дата" in err


def test_bad_check_argument(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    assert run_in(tmp_path, "form", "--check", "broken") == 2
    assert "bad --check" in capsys.readouterr().err


DECLARED = """
[templates.note]
kind = "note"
title = "Заметка"
sections = ["Описание"]

[[templates.note.field]]
axis = "name"
kind = "text"
required = true
"""


def test_declared_template_is_used(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "project.toml").write_text(DECLARED, encoding="utf-8")
    project(tmp_path)
    capsys.readouterr()
    assert run_in(tmp_path, "form", "--template", "note") == 0
    out = capsys.readouterr().out
    assert "шаблон note" in out
    assert "name: text *" in out
    assert "created" not in out, "объявленный шаблон важнее схемы"


def test_render_prints_note(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "project.toml").write_text(DECLARED, encoding="utf-8")
    project(tmp_path)
    capsys.readouterr()
    assert (
        run_in(tmp_path, "form", "--template", "note", "--check", "name=Berserk", "--render") == 0
    )
    out = capsys.readouterr().out
    assert "name: Berserk" in out
    assert "## Описание" in out


def test_unknown_template(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    assert run_in(tmp_path, "form", "--template", "nope") == 2
    assert "не объявлен" in capsys.readouterr().err
