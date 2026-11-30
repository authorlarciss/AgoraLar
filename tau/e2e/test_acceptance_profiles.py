"""Приёмка универсальности: три фикстуры через один конвейер (ADR-0038/0039).

Каждая фикстура — свой домен (заметки, видеоархив, деревья навыков), но
принимается она **профилем как данными**: ни ядро, ни продукт про эти домены
не знают. Критерий ADR-0038 — новая фикстура не требует кода домена.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from nu.gamma._internal.cli import main

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "acceptance"


def run_in(cwd: Path, *argv: str) -> int:
    previous = Path.cwd()
    os.chdir(cwd)
    try:
        return main(list(argv))
    finally:
        os.chdir(previous)


def declare(tmp_path: Path, *, axes: dict[str, str], scalars: tuple[str, ...]) -> None:
    for name, kind in axes.items():
        assert (
            run_in(
                tmp_path,
                "schema",
                "add-axis",
                "--name",
                name,
                "--kind",
                kind,
                *(["--multi"] if kind != "measurable" else []),
            )
            == 0
        )
    for scalar in scalars:
        assert run_in(tmp_path, "schema", "add-scalar", "--name", scalar) == 0


def write_config(tmp_path: Path, *, profile: str, plugins: str = "") -> None:
    text = f"""store = "sqlite"
data = "{tmp_path / "vault.sqlite3"}"

{profile}
"""
    if plugins:
        text += plugins
    (tmp_path / "agoralar.toml").write_text(text, encoding="utf-8")


def sync(tmp_path: Path, source: str, root: Path, source_id: str) -> int:
    return run_in(
        tmp_path,
        "sync",
        "--source",
        source,
        "--root",
        str(root),
        "--source-id",
        source_id,
        "--state-file",
        str(tmp_path / "sync.json"),
        "--apply",
    )


@pytest.mark.e2e
def test_notes_fixture_is_accepted_by_profile(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    vault = tmp_path / "vault"
    shutil.copytree(FIXTURES / "notes", vault)
    write_config(
        tmp_path,
        profile="""
[source_profile]
name = "obsidian-notes"
source = "markdown"
default_kind = "note"
exclude = [".obsidian/**", "templates/**"]
tags_axis = "tags"
links_axis = "links"

[[source_profile.depth]]
axis = "folder"
""",
    )
    declare(
        tmp_path,
        axes={
            "folder": "categorical",
            "tags": "categorical",
            "links": "reference",
            "created": "measurable",
        },
        scalars=("title", "path", "filename"),
    )

    assert sync(tmp_path, "markdown", vault, "vault") == 0
    out = capsys.readouterr().out
    assert "profile obsidian-notes" in out
    assert "scanned: 2" in out, "служебные файлы (.obsidian, templates) исключены профилем"
    assert "исключено 1" in out, "templates/ исключён профилем"
    assert "applied: 2" in out


@pytest.mark.e2e
def test_video_fixture_is_accepted_by_profile(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    library = tmp_path / "library"
    shutil.copytree(FIXTURES / "video", library)
    write_config(
        tmp_path,
        profile="""
[source_profile]
name = "video-archive"
source = "filesystem"
default_kind = "object"
kind_by_suffix = { ".mp4" = "video" }

[[source_profile.depth]]
axis = "owner"

[[source_profile.depth]]
axis = "media"

[[source_profile.depth]]
axis = "shelf"

[[source_profile.depth]]
axis = "section"

[[source_profile.depth]]
axis = "title"
""",
        plugins="""
[plugins.filesystem]
levels = ["owner", "media", "shelf", "section", "title"]
""",
    )
    declare(
        tmp_path,
        axes={
            "owner": "categorical",
            "media": "categorical",
            "shelf": "categorical",
            "section": "categorical",
            "title": "categorical",
            "code": "categorical",
            "format": "categorical",
        },
        scalars=("path", "filename"),
    )

    assert sync(tmp_path, "filesystem", library, "owner-media") == 0
    out = capsys.readouterr().out
    assert "profile video-archive" in out
    assert "scanned: 2" in out, "эдит в родительской папке — короткий путь, не потеря"
    assert "виды: video=2" in out
    assert "applied: 2" in out


@pytest.mark.e2e
def test_skills_fixture_is_accepted_by_profile(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    skills = tmp_path / "skills"
    shutil.copytree(FIXTURES / "skills", skills)
    write_config(
        tmp_path,
        profile="""
[source_profile]
name = "skill-tree"
source = "filesystem"
default_kind = "skill"
kind_by_suffix = { ".json" = "skill" }

[[source_profile.depth]]
axis = "zone"

[[source_profile.depth]]
axis = "title"
""",
        plugins="""
[plugins.filesystem]
levels = ["zone", "title"]
suffixes = [".json"]
""",
    )
    declare(
        tmp_path,
        axes={
            "zone": "categorical",
            "title": "categorical",
            "code": "categorical",
            "format": "categorical",
        },
        scalars=("path", "filename"),
    )

    assert sync(tmp_path, "filesystem", skills, "skills") == 0
    out = capsys.readouterr().out
    assert "profile skill-tree" in out
    assert "scanned: 2" in out
    assert "виды: skill=2" in out
    assert "applied: 2" in out
