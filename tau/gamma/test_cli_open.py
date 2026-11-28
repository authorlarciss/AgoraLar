"""CLI `open`: регистрация проекта без запуска сервера (5.4)."""

from __future__ import annotations

from pathlib import Path

import pytest

from nu.gamma._internal.cli import main


@pytest.fixture(autouse=True)
def state_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGORALAR_STATE_HOME", str(tmp_path / "state"))


def test_open_registers_project(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project = tmp_path / "archive"
    project.mkdir()
    (project / "agoralar.toml").write_text('store = "sqlite"\n', encoding="utf-8")

    assert main(["open", str(project), "--no-serve"]) == 0
    out = capsys.readouterr().out
    assert "проект:" in out and "маркер:" in out
    assert (project / "project.agoralar").is_file()

    assert main(["open", str(project), "--no-serve"]) == 0
    assert (tmp_path / "state" / "recent.json").is_file()


def test_open_without_config_explains_next_step(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "empty"
    folder.mkdir()
    assert main(["open", str(folder), "--no-serve"]) == 2
    err = capsys.readouterr().err
    assert "нет agoralar.toml" in err
    assert "init --template" in err
    assert not (folder / "project.agoralar").exists()
