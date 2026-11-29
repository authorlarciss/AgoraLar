"""CLI: понятные ошибки вместо тихих провалов (долг покрытия 6)."""

from __future__ import annotations

from pathlib import Path

import pytest

from nu.gamma._internal.cli import main


def run(tmp_path: Path, *argv: str) -> int:
    return main(["--store", "json", "--data", str(tmp_path / "vault.json"), *argv])


def seed_text_note(tmp_path: Path) -> str:
    body = tmp_path / "note.txt"
    body.write_text("noir city", encoding="utf-8")
    assert run(tmp_path, "artifact", "put", str(body), "--media-type", "text/plain") == 0
    return "placeholder"


def test_bad_artifact_tokens_are_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(tmp_path, "put", "--id", "x", "--kind", "note", "--artifact", "bad") == 2
    assert "expected role=hash" in capsys.readouterr().err

    body = tmp_path / "data.bin"
    body.write_bytes(b"data")
    assert run(tmp_path, "artifact", "put", str(body), "--media-type", "text/plain") == 0
    content_hash = capsys.readouterr().out.split()[0]

    assert (
        run(
            tmp_path,
            "put",
            "--id",
            "x",
            "--kind",
            "note",
            "--artifact",
            f"a={content_hash}",
            "--artifact",
            f"a={content_hash}",
        )
        == 2
    )
    assert "given twice" in capsys.readouterr().err

    assert run(tmp_path, "put", "--id", "x", "--kind", "note", "--artifact", f"a={'0' * 64}") == 2
    assert "unknown artifact" in capsys.readouterr().err


def test_patch_requires_operations_and_values(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(tmp_path, "patch") == 2
    assert "хотя бы один" in capsys.readouterr().err

    assert run(tmp_path, "patch", "--set", "theme=") == 2
    assert "хотя бы одно значение" in capsys.readouterr().err


def test_extract_rejects_non_extractor(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(tmp_path, "extract", "--id", "x", "--extractor", "json") == 2
    assert "не экстрактор" in capsys.readouterr().err


def test_similar_rejects_non_analyzer_embedder(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(tmp_path, "similar", "--text", "x", "--embedder", "json") == 2
    assert "не анализатор-эмбеддер" in capsys.readouterr().err


def test_artifact_get_into_directory_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    body = tmp_path / "note.txt"
    body.write_text("data", encoding="utf-8")
    assert run(tmp_path, "artifact", "put", str(body), "--media-type", "text/plain") == 0
    content_hash = capsys.readouterr().out.split()[0]

    target = tmp_path / "dir"
    target.mkdir()
    assert run(tmp_path, "artifact", "get", content_hash, "--out", str(target)) == 2
    assert "cannot write" in capsys.readouterr().err


def test_analyze_counts_skipped_and_up_to_date(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    seed_text_note(tmp_path)
    capsys.readouterr()
    content_hash = ""

    # Достаём адрес последнего артефакта из списка.
    assert run(tmp_path, "artifact", "ls", "--json") == 0
    import json

    content_hash = json.loads(capsys.readouterr().out)[0]["content_hash"]
    assert (
        run(tmp_path, "put", "--id", "note", "--kind", "note", "--artifact", f"body={content_hash}")
        == 0
    )
    capsys.readouterr()

    assert run(tmp_path, "analyze", "--analyzer", "image", "--input-role", "body") == 0
    assert "skipped by media type: 1" in capsys.readouterr().out

    assert run(tmp_path, "analyze", "--analyzer", "hashing", "--input-role", "body", "--apply") == 0
    capsys.readouterr()
    assert run(tmp_path, "analyze", "--analyzer", "hashing", "--input-role", "body") == 0
    assert "up to date: 1" in capsys.readouterr().out


def test_serve_refuses_public_without_token(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AGORALAR_TOKEN", raising=False)
    assert run(tmp_path, "serve", "--host", "0.0.0.0", "--port", "0") == 2
    assert "without auth" in capsys.readouterr().err


def test_serve_rejects_ui_without_index(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    empty = tmp_path / "ui"
    empty.mkdir()
    assert run(tmp_path, "serve", "--ui", str(empty), "--port", "0") == 2
    assert "index.html" in capsys.readouterr().err
