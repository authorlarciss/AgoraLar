"""CLI артефактов: gc удаляет только сирот (6.2)."""

from __future__ import annotations

from pathlib import Path

import pytest

from nu.gamma._internal.cli import main


def run(tmp_path: Path, *argv: str) -> int:
    return main(["--store", "json", "--data", str(tmp_path / "vault.json"), *argv])


def put_file(tmp_path: Path, name: str, data: bytes) -> str:
    path = tmp_path / name
    path.write_bytes(data)
    return str(path)


def test_artifact_gc_removes_only_orphans(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    used = put_file(tmp_path, "used.bin", b"used bytes")
    orphan = put_file(tmp_path, "orphan.bin", b"orphan bytes")

    assert run(tmp_path, "artifact", "put", used, "--media-type", "video/mp4") == 0
    used_hash = capsys.readouterr().out.split()[0]
    assert run(tmp_path, "artifact", "put", orphan, "--media-type", "image/png") == 0
    capsys.readouterr()

    assert (
        run(tmp_path, "put", "--id", "v1", "--kind", "video", "--artifact", f"media={used_hash}")
        == 0
    )
    capsys.readouterr()

    assert run(tmp_path, "artifact", "gc") == 0
    out = capsys.readouterr().out
    assert "недостижимых артефактов: 1" in out
    assert "dry-run" in out

    assert run(tmp_path, "artifact", "gc", "--apply") == 0
    assert "удалено: 1" in capsys.readouterr().out

    assert run(tmp_path, "artifact", "ls") == 0
    listing = capsys.readouterr().out
    assert used_hash in listing
    assert "orphan" not in listing


def test_artifact_gc_with_nothing_to_do(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(tmp_path, "artifact", "gc", "--apply") == 0
    out = capsys.readouterr().out
    assert "недостижимых артефактов: 0" in out
    assert "удалено: 0" in out
