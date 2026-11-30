"""Код раскладывается в оси, title не обязателен (ADR-0042)."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from nu.gamma._internal.cli import main
from nu.psi.contracts.iota import load_config
from nu.psi.product import build_product

FILE = "clip_1738099584068.mp4"


def run_in(cwd: Path, *argv: str) -> int:
    previous = Path.cwd()
    os.chdir(cwd)
    try:
        return main(list(argv))
    finally:
        os.chdir(previous)


def prepare(tmp_path: Path, *, levels: str, config: str) -> None:
    parts = ["Owner", "Video", "Treat", "Anime", "VTA Berserk"][: len(levels.split(","))]
    folder = tmp_path / "library"
    for part in parts:
        folder = folder / part
    folder.mkdir(parents=True)
    (folder / FILE).write_bytes(b"video")
    (tmp_path / "agoralar.toml").write_text(
        config.format(data=tmp_path / "vault.sqlite3"), encoding="utf-8"
    )
    for axis in (
        "owner",
        "media",
        "shelf",
        "section",
        "title",
        "format",
        "type",
        "purpose",
        "category",
        "author",
    ):
        assert run_in(tmp_path, "schema", "add-axis", "--name", axis, "--kind", "categorical") == 0
    assert run_in(tmp_path, "schema", "add-axis", "--name", "taken_at", "--kind", "measurable") == 0
    for scalar in ("path", "filename"):
        assert run_in(tmp_path, "schema", "add-scalar", "--name", scalar) == 0
    assert (
        run_in(
            tmp_path,
            "sync",
            "--source",
            "filesystem",
            "--root",
            str(tmp_path / "library"),
            "--source-id",
            "library",
            "--levels",
            levels,
            "--state-file",
            str(tmp_path / "sync.json"),
            "--apply",
        )
        == 0
    )


def facets_of(tmp_path: Path) -> dict[str, list[str]]:
    async def read() -> dict[str, list[str]]:
        product = build_product(config=load_config(tmp_path / "agoralar.toml"))
        entities = await product.core.storage.list_entities()
        assert len(entities) == 1
        return {
            axis: [str(getattr(value, "value", value)) for value in values]
            for axis, values in entities[0].facets.items()
        }

    return asyncio.run(read())


CONFIG = """store = "sqlite"
data = "{data}"

[source_profile]
name = "video"
source = "filesystem"
strip_codes = true

[source_profile.code_axes]
VTA = {{ type = "video", purpose = "treat", category = "anime" }}

[plugins.filesystem]
levels = ["owner", "media", "shelf", "section", "title"]
"""


@pytest.mark.e2e
def test_code_axes_replace_code_facet(tmp_path: Path) -> None:
    prepare(tmp_path, levels="owner,media,shelf,section,title", config=CONFIG)
    facets = facets_of(tmp_path)
    assert facets["type"] == ["video"]
    assert facets["purpose"] == ["treat"]
    assert facets["category"] == ["anime"]
    assert "code" not in facets, "код не дублируется фасетом"
    assert facets["title"] == ["Berserk"], "код снят с названия"


@pytest.mark.e2e
def test_title_is_optional(tmp_path: Path) -> None:
    config = """store = "sqlite"
data = "{data}"

[source_profile]
name = "video"
source = "filesystem"

[plugins.filesystem]
levels = ["owner", "media", "shelf", "section"]
"""
    prepare(tmp_path, levels="owner,media,shelf,section", config=config)
    facets = facets_of(tmp_path)
    assert "title" not in facets, "название появляется только если ось объявлена"
    assert facets["section"] == ["Anime"]
