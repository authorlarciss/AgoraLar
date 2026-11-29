"""CLI: превью изображения встроенным анализатором `image` (6.4)."""

from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from nu.gamma._internal.cli import main


def run(tmp_path: Path, *argv: str) -> int:
    return main(["--store", "json", "--data", str(tmp_path / "vault.json"), *argv])


def make_png(path: Path, size: tuple[int, int]) -> None:
    Image.new("RGB", size, "blue").save(path, format="PNG")


def test_analyze_makes_image_preview(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source = tmp_path / "original.png"
    make_png(source, (200, 100))

    assert run(tmp_path, "artifact", "put", str(source), "--media-type", "image/png") == 0
    content_hash = capsys.readouterr().out.split()[0]
    assert (
        run(
            tmp_path,
            "put",
            "--id",
            "pic",
            "--kind",
            "image",
            "--artifact",
            f"original={content_hash}",
        )
        == 0
    )
    capsys.readouterr()

    assert (
        run(
            tmp_path,
            "analyze",
            "--analyzer",
            "image",
            "--input-role",
            "original",
            "--option",
            "max_px=50",
            "--apply",
        )
        == 0
    )
    capsys.readouterr()

    assert run(tmp_path, "show", "--id", "pic", "--json") == 0
    entity = json.loads(capsys.readouterr().out)
    preview = entity["artifacts"]["preview"]
    assert preview["media_type"] == "image/png"
    assert preview["derived_by"]["plugin"] == "image"

    target = tmp_path / "preview.png"
    assert run(tmp_path, "artifact", "get", preview["content_hash"], "--out", str(target)) == 0
    with Image.open(BytesIO(target.read_bytes())) as image:
        assert image.size == (50, 25)
