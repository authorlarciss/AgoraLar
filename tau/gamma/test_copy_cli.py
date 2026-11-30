"""CLI копирования источника в данные проекта (ADR-0034)."""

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


def project_with_one_object(tmp_path: Path) -> Path:
    source = tmp_path / "src"
    folder = source / "owner" / "clip"
    folder.mkdir(parents=True)
    (folder / "clip.mp4").write_bytes(b"video-bytes")
    (tmp_path / "agoralar.toml").write_text(
        f'''store = "sqlite"
data = "{tmp_path / "vault.sqlite3"}"

[plugins.filesystem]
levels = ["owner", "title"]
''',
        encoding="utf-8",
    )
    for axis in ("owner", "title", "format"):
        assert run_in(tmp_path, "schema", "add-axis", "--name", axis, "--kind", "categorical") == 0
    for scalar in ("path", "filename"):
        assert run_in(tmp_path, "schema", "add-scalar", "--name", scalar) == 0
    assert (
        run_in(
            tmp_path,
            "sync",
            "--source",
            "filesystem",
            "--root",
            str(source),
            "--source-id",
            "src",
            "--state-file",
            str(tmp_path / "sync.json"),
            "--apply",
        )
        == 0
    )
    return source


def test_dry_run_prints_plan_without_copying(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = project_with_one_object(tmp_path)
    target = tmp_path / "dst"
    assert run_in(tmp_path, "copy", "--source", str(source), "--target", str(target)) == 0
    out = capsys.readouterr().out
    assert "к копированию: 1" in out
    assert "dry run" in out
    assert not target.exists()


def test_apply_copies_files(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source = project_with_one_object(tmp_path)
    target = tmp_path / "dst"
    assert (
        run_in(tmp_path, "copy", "--source", str(source), "--target", str(target), "--apply") == 0
    )
    assert "скопировано: 1" in capsys.readouterr().out
    assert (target / "owner" / "clip" / "clip.mp4").read_bytes() == b"video-bytes"


def test_move_requires_confirmation(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source = project_with_one_object(tmp_path)
    assert (
        run_in(
            tmp_path,
            "copy",
            "--source",
            str(source),
            "--target",
            str(tmp_path / "dst"),
            "--apply",
            "--move",
        )
        == 2
    )
    assert "--confirm-move" in capsys.readouterr().err
    assert (source / "owner" / "clip" / "clip.mp4").exists(), "без подтверждения источник цел"


def test_missing_source_is_an_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert (
        run_in(tmp_path, "copy", "--source", str(tmp_path / "nope"), "--target", str(tmp_path)) == 2
    )
    assert "не каталог" in capsys.readouterr().err


def test_json_plan_is_machine_readable(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source = project_with_one_object(tmp_path)
    assert (
        run_in(tmp_path, "copy", "--source", str(source), "--target", str(tmp_path / "d"), "--json")
        == 0
    )
    out = capsys.readouterr().out
    start = out.index("{")
    end = out.rindex("}") + 1
    payload = json.loads(out[start:end])
    assert payload["objects"] == 1
    assert payload["fits"] is True
