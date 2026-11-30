"""Зоны профиля на реальном источнике: редкая глубина становится осью (ADR-0041)."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from nu.gamma._internal.cli import main
from nu.psi.contracts.iota import load_config
from nu.psi.product import build_product


def run_in(cwd: Path, *argv: str) -> int:
    previous = Path.cwd()
    os.chdir(cwd)
    try:
        return main(list(argv))
    finally:
        os.chdir(previous)


def make_vault(root: Path) -> None:
    files = {
        "Characters/team-a/alpha.md": "---\ntags: [hero]\n---\n# Alpha\n",
        "Characters/team-a/chars/hero.md": "# Hero\n",
        "Characters/team-a/drafts/skip.md": "# Skip\n",
        "Worlds/planet-1/lore.md": "# Lore\n",
    }
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


CONFIG = """store = "sqlite"
data = "{data}"

[source_profile]
name = "zoned-notes"
source = "markdown"
default_kind = "note"

[[source_profile.zone]]
match = "Characters/*"
kind = "character-note"
exclude = ["Characters/*/drafts/**"]

[[source_profile.zone.depth]]
axis = "team"

[source_profile.zone.extra]
axis = "character"

[plugins.markdown]
root = "vault"
source_id = "vault"
"""


def sync_and_read(tmp_path: Path) -> dict[str, dict[str, list[str]]]:
    make_vault(tmp_path / "vault")
    (tmp_path / "agoralar.toml").write_text(
        CONFIG.format(data=tmp_path / "vault.sqlite3"), encoding="utf-8"
    )
    for axis, kind in (
        ("folder", "categorical"),
        ("team", "categorical"),
        ("character", "categorical"),
        ("tags", "categorical"),
    ):
        assert (
            run_in(tmp_path, "schema", "add-axis", "--name", axis, "--kind", kind, "--multi") == 0
        )
    for scalar in ("title", "path", "filename"):
        assert run_in(tmp_path, "schema", "add-scalar", "--name", scalar) == 0
    assert (
        run_in(
            tmp_path,
            "sync",
            "--source",
            "markdown",
            "--root",
            str(tmp_path / "vault"),
            "--source-id",
            "vault",
            "--state-file",
            str(tmp_path / "sync.json"),
            "--apply",
        )
        == 0
    )

    async def read() -> dict[str, dict[str, list[str]]]:
        product = build_product(config=load_config(tmp_path / "agoralar.toml"))
        result: dict[str, dict[str, list[str]]] = {}
        for entity in await product.core.storage.list_entities():
            key = str(entity.origin.key) if entity.origin else entity.id
            result[key] = {
                axis: [str(getattr(value, "value", value)) for value in values]
                for axis, values in entity.facets.items()
            }
        return result

    return asyncio.run(read())


@pytest.mark.e2e
def test_zone_gives_kind_and_axis_to_subtree(tmp_path: Path) -> None:
    facets = sync_and_read(tmp_path)
    assert "Characters/team-a/drafts/skip.md" not in facets, "exclude зоны работает"
    alpha = facets["Characters/team-a/alpha.md"]
    assert alpha["team"] == ["team-a"]
    assert "character" not in alpha, "редкий уровень не появляется у объекта без него"
    hero = facets["Characters/team-a/chars/hero.md"]
    assert hero["team"] == ["team-a"]
    assert hero["character"] == ["chars"], "редкая глубина стала отдельной осью"


@pytest.mark.e2e
def test_object_outside_zone_uses_profile_rules(tmp_path: Path) -> None:
    facets = sync_and_read(tmp_path)
    lore = facets["Worlds/planet-1/lore.md"]
    assert "team" not in lore
    assert "character" not in lore
