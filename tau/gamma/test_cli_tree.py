"""CLI `tree analyze`: отчёт о структуре без записи (ADR-0041)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from nu.gamma._internal.cli import main


def make_tree(root: Path) -> None:
    for name in ("alpha", "beta"):
        folder = root / "Notes" / "Characters" / name
        folder.mkdir(parents=True)
        (folder / "note.md").write_text("x", encoding="utf-8")
    (root / "Notes" / ".obsidian").mkdir()
    (root / "Notes" / ".obsidian" / "workspace.json").write_text("{}", encoding="utf-8")


def test_report_is_printed(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    make_tree(tmp_path)
    assert main(["tree", "analyze", "--root", str(tmp_path), "--suffixes", ".md"]) == 0
    out = capsys.readouterr().out
    assert "объектов: 2" in out
    assert "глубины: 3 ур.: 2" in out
    assert "alpha, beta" in out, "видно значения уровня, а не только счётчик"
    assert "решение о разметке — за человеком" in out


def test_json_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    make_tree(tmp_path)
    assert main(["tree", "analyze", "--root", str(tmp_path), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["objects"] == 2
    assert data["depth_histogram"] == {"3": 2}
    assert data["zones"][0]["levels"][2]["top"] == ["alpha", "beta"]


def test_missing_root_is_an_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["tree", "analyze", "--root", str(tmp_path / "nope")]) == 2
    assert "не каталог" in capsys.readouterr().err


CONFIG = """store = "sqlite"
data = "{data}"

[source_profile]
name = "video"
source = "filesystem"
"""


def apply(tmp_path: Path, *argv: str) -> int:
    return main(["tree", "apply", "--config", str(tmp_path / "agoralar.toml"), *argv])


def make_config(tmp_path: Path) -> Path:
    path = tmp_path / "agoralar.toml"
    path.write_text(CONFIG.format(data=tmp_path / "vault.sqlite3"), encoding="utf-8")
    return path


def test_apply_adds_zone_to_config(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    make_config(tmp_path)
    assert apply(tmp_path, "--match", "Owner/Unsorted", "--kind", "image") == 0
    assert "зона 'Owner/Unsorted' добавлена" in capsys.readouterr().out
    from nu.iota.public import load_config

    profile = load_config(tmp_path / "agoralar.toml").profile
    assert profile is not None
    assert profile.zones[0].matches == ("Owner/Unsorted",)
    assert profile.zones[0].kind == "image"


def test_apply_writes_depth_axes(tmp_path: Path) -> None:
    make_config(tmp_path)
    assert apply(tmp_path, "--match", "Owner/Video", "--depth", "treat,section,title") == 0
    from nu.iota.public import load_config

    zone = load_config(tmp_path / "agoralar.toml").profile.zones[0]  # type: ignore[union-attr]
    assert tuple(level.axis for level in zone.depth) == ("treat", "section", "title")


def test_apply_dry_run_does_not_write(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = make_config(tmp_path)
    before = path.read_text(encoding="utf-8")
    assert apply(tmp_path, "--match", "Owner", "--dry-run") == 0
    assert "dry run" in capsys.readouterr().out
    assert path.read_text(encoding="utf-8") == before


def test_apply_refuses_duplicate_match(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    make_config(tmp_path)
    assert apply(tmp_path, "--match", "Owner", "--depth", "type") == 0
    assert apply(tmp_path, "--match", "Owner", "--depth", "other") == 2
    assert "уже размечен" in capsys.readouterr().err


def test_apply_without_profile_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "agoralar.toml").write_text('store = "sqlite"', encoding="utf-8")
    assert apply(tmp_path, "--match", "Owner") == 2
    assert "нет [source_profile]" in capsys.readouterr().err


def export_run(tmp_path: Path, *argv: str) -> int:
    from nu.gamma._internal.commands.parser import build_parser
    from nu.gamma._internal.commands.tree import run_tree_export

    args = build_parser().parse_args(
        ["tree", "export", "--config", str(tmp_path / "agoralar.toml"), *argv]
    )
    return asyncio.run(run_tree_export(args))


def run_in(cwd: Path, *argv: str) -> int:
    import os

    previous = Path.cwd()
    os.chdir(cwd)
    try:
        return main(list(argv))
    finally:
        os.chdir(previous)


def store_with_object(tmp_path: Path) -> None:
    make_config(tmp_path)
    assert run_in(tmp_path, "schema", "add-axis", "--name", "zone", "--kind", "categorical") == 0
    assert run_in(tmp_path, "schema", "add-scalar", "--name", "name") == 0
    assert (
        run_in(tmp_path, "put", "--id", "s1", "--kind", "skill", "--scalar", "name=Fireball") == 0
    )


def test_export_writes_tree(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    store_with_object(tmp_path)
    out = tmp_path / "tree"
    assert export_run(tmp_path, "--root", str(out), "--depth", "zone,name") == 0
    assert "записано файлов" in capsys.readouterr().out
    written = list(out.rglob("*.json"))
    assert len(written) == 1
    assert "Fireball" in written[0].read_text(encoding="utf-8")


def test_export_json_plan(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    store_with_object(tmp_path)
    assert (
        export_run(
            tmp_path, "--root", str(tmp_path / "tree2"), "--depth", "zone", "--json", "--dry-run"
        )
        == 0
    )
    out = capsys.readouterr().out
    assert '"files": 1' in out
    assert "dry run" in out


def test_export_dry_run_writes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    store_with_object(tmp_path)
    out = tmp_path / "tree"
    assert export_run(tmp_path, "--root", str(out), "--depth", "zone", "--dry-run") == 0
    assert "dry run" in capsys.readouterr().out
    assert not out.exists()


def test_export_requires_depth(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    make_config(tmp_path)
    assert export_run(tmp_path, "--root", str(tmp_path / "tree")) == 2
    assert "нужен --depth" in capsys.readouterr().err


def test_export_reports_ambiguity(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Объект с двумя значениями по оси попадает в отчёт, а не в случайную папку."""
    import asyncio

    from axislar_core.contracts import CategoricalValue, Entity, EntityId

    from nu.psi.contracts.iota import load_config
    from nu.psi.product import build_product

    make_config(tmp_path)
    config = load_config(tmp_path / "agoralar.toml")

    async def seed() -> None:
        product = build_product(config=config)
        await product.core.add_axis(
            AxisDefinition(name="zone", kind=AxisKind.CATEGORICAL, multi=True)
        )
        await product.core.upsert(
            Entity(
                id=EntityId("m-1"),
                kind="video",
                facets={"zone": (CategoricalValue(value="one"), CategoricalValue(value="two"))},
            )
        )

    from axislar_core.contracts import AxisDefinition, AxisKind

    asyncio.run(seed())
    assert export_run(tmp_path, "--root", str(tmp_path / "tree"), "--depth", "zone") == 0
    err = capsys.readouterr().err
    assert "несколько значений по zone" in err


def test_export_rejects_unknown_multi_policy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_config(tmp_path)
    assert (
        export_run(tmp_path, "--root", str(tmp_path / "t"), "--depth", "zone", "--multi", "all")
        == 0
    )
