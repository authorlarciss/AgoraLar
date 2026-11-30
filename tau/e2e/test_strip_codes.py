"""Чистка легаси-кодов из профиля доходит до источника (ADR-0041 §5)."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from nu.gamma._internal.cli import main
from nu.psi.product import build_product

CODE = "VTA"


def run_in(cwd: Path, *argv: str) -> int:
    previous = Path.cwd()
    os.chdir(cwd)
    try:
        return main(list(argv))
    finally:
        os.chdir(previous)


def prepare(tmp_path: Path, *, profile_extra: str) -> Path:
    folder = tmp_path / "library" / "Owner" / "Video" / "Treat" / "Anime" / f"{CODE} Berserk"
    folder.mkdir(parents=True)
    (folder / "clip.mp4").write_bytes(b"video")
    (tmp_path / "agoralar.toml").write_text(
        f'''store = "sqlite"
data = "{tmp_path / "vault.sqlite3"}"

[source_profile]
name = "video"
source = "filesystem"
{profile_extra}

[plugins.filesystem]
levels = ["owner", "media", "shelf", "section", "title"]
''',
        encoding="utf-8",
    )
    for axis in ("owner", "media", "shelf", "section", "title", "code", "format"):
        assert run_in(tmp_path, "schema", "add-axis", "--name", axis, "--kind", "categorical") == 0
    assert run_in(tmp_path, "schema", "add-scalar", "--name", "path") == 0
    assert run_in(tmp_path, "schema", "add-scalar", "--name", "filename") == 0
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
            "--state-file",
            str(tmp_path / "sync.json"),
            "--apply",
        )
        == 0
    )
    return tmp_path


def title_of(tmp_path: Path) -> str:
    from nu.psi.contracts.iota import load_config

    async def read() -> list[str]:
        product = build_product(config=load_config(tmp_path / "agoralar.toml"))
        entities = await product.core.storage.list_entities()
        return [str(getattr(entity.facets["title"][0], "value", "")) for entity in entities]

    titles = asyncio.run(read())
    assert len(titles) == 1
    return titles[0]


@pytest.mark.e2e
def test_codes_are_stripped_by_default(tmp_path: Path) -> None:
    prepare(tmp_path, profile_extra="")
    assert title_of(tmp_path) == "Berserk"


@pytest.mark.e2e
def test_flag_keeps_original_title(tmp_path: Path) -> None:
    prepare(tmp_path, profile_extra="strip_codes = false")
    assert title_of(tmp_path) == f"{CODE} Berserk"
