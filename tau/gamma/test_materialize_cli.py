"""CLI materialize: заметки и зеркала во внутреннем хранилище (ADR-0035)."""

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


def test_dry_run_lists_notes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    assert run_in(tmp_path, "materialize") == 0
    out = capsys.readouterr().out
    assert "заметок: 1" in out
    assert "dry run" in out
    assert not (tmp_path / "notes").exists()


def test_apply_writes_note(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    assert run_in(tmp_path, "materialize", "--apply") == 0
    printed = capsys.readouterr().out
    assert "записано заметок: 1" in printed
    assert list((tmp_path / "notes").glob("*.md"))


def test_views_are_created(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project(tmp_path)
    assert run_in(tmp_path, "materialize", "--apply", "--view", "by-zone=tags") == 0
    assert "зеркало by-zone" in capsys.readouterr().out
    assert (tmp_path / "views" / "by-zone").is_dir()


def test_bad_view_is_rejected(tmp_path: Path) -> None:
    project(tmp_path)
    with pytest.raises(SystemExit, match="bad --view"):
        run_in(tmp_path, "materialize", "--view", "broken")


async def test_materialize_with_blobs(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Медиа выгружаются потоком по хэшу (ADR-0035 §4)."""
    from io import BytesIO
    from typing import Any, cast

    from axislar_core.contracts import ArtifactRef, Entity, EntityId

    from nu.gamma._internal.commands.materialize import run_materialize
    from nu.gamma._internal.commands.parser import build_parser

    class Storage:
        def __init__(self) -> None:
            self.entity = Entity(
                id=EntityId("n1"),
                kind="video",
                artifacts={
                    "media": ArtifactRef(content_hash="c" * 64, media_type="video/mp4", size=4)
                },
            )

        async def list_entities(self, include_deleted: bool = False) -> tuple[Entity, ...]:
            return (self.entity,)

        async def open_artifact(self, content_hash: str) -> BytesIO:
            return BytesIO(b"data")

    class Core:
        def __init__(self) -> None:
            self.storage = Storage()

    class Product:
        def __init__(self) -> None:
            self.core = Core()
            self.base = tmp_path

    arguments = build_parser().parse_args(
        ["materialize", "--apply", "--blobs", "--data", str(tmp_path)]
    )
    assert await run_materialize(arguments, cast(Any, Product())) == 0
    out = capsys.readouterr().out
    assert "медиа: 1 ссылок" in out
    blob = tmp_path / "media" / "blobs" / "cc" / ("c" * 64 + ".mp4")
    assert blob.read_bytes() == b"data"
