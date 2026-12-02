"""FS-источник: контракт синхронизации, фасеты, рассогласования."""

from __future__ import annotations

from pathlib import Path

import pytest
from axislar_core.contracts import (
    AxisDefinition,
    AxisKind,
    CategoricalValue,
    ScalarDefinition,
    StorageSchema,
    TextValue,
    run_source_sync_contract,
)

from agora_source_filesystem import (
    FilesystemSource,
    create,
    parse_filename,
    partial_hash,
    plugin,
)

SCHEMA = StorageSchema(
    axes=(
        AxisDefinition(name="owner", kind=AxisKind.CATEGORICAL),
        AxisDefinition(name="media", kind=AxisKind.CATEGORICAL),
        AxisDefinition(name="shelf", kind=AxisKind.CATEGORICAL),
        AxisDefinition(name="section", kind=AxisKind.CATEGORICAL),
        AxisDefinition(name="title", kind=AxisKind.CATEGORICAL),
        AxisDefinition(name="code", kind=AxisKind.CATEGORICAL),
        AxisDefinition(name="author", kind=AxisKind.CATEGORICAL),
        AxisDefinition(name="taken_at", kind=AxisKind.MEASURABLE),
        AxisDefinition(name="format", kind=AxisKind.CATEGORICAL),
    ),
    scalars=(ScalarDefinition(name="path"), ScalarDefinition(name="filename")),
)


def tree(tmp_path: Path, name: str = "gutsu__2025-01-29-00-26-24_1738099584068.mp4") -> Path:
    folder = tmp_path / "Owner" / "Video" / "Treat" / "Anime" / "VTA Berserk"
    folder.mkdir(parents=True)
    (folder / name).write_bytes(b"video-bytes")
    return tmp_path


def source(root: Path, **options: object) -> FilesystemSource:
    return create({"root": str(root), "source_id": "owner-media", **options})


async def test_source_passes_sync_contract(tmp_path: Path) -> None:
    tree(tmp_path)
    await run_source_sync_contract(lambda: source(tmp_path), SCHEMA)


async def test_axes_and_filename_facets(tmp_path: Path) -> None:
    tree(tmp_path)
    entities = [entity async for entity in source(tmp_path).scan()]
    assert len(entities) == 1
    entity = entities[0]

    values = {name: getattr(facet[0], "value", None) for name, facet in entity.facets.items()}
    assert values["owner"] == "Owner"
    assert values["media"] == "Video"
    assert values["shelf"] == "Treat"
    assert values["section"] == "Anime"
    assert values["title"] == "Berserk", "код должен уйти из title"
    assert "code" not in entity.facets, "код — это оси, а не отдельный фасет (ADR-0042)"
    assert values["author"] == "gutsu"
    assert values["format"] == "mp4"
    assert values["taken_at"] == pytest.approx(1738099584.068)

    assert entity.scalars["filename"].startswith("gutsu__")
    assert entity.scalars["path"].endswith(".mp4")
    assert entity.origin is not None and entity.origin.content_hash


async def test_code_is_decomposed_into_axes(tmp_path: Path) -> None:
    tree(tmp_path)
    src = source(
        tmp_path,
        code_axes={"VTA": {"type": "video", "purpose": "treat", "category": "anime"}},
    )
    entities = [entity async for entity in src.scan()]
    facets = entities[0].facets
    for axis, expected in (("type", "video"), ("purpose", "treat"), ("category", "anime")):
        value = facets[axis][0]
        assert isinstance(value, CategoricalValue) and value.value == expected
    assert "code" not in facets


async def test_code_without_mapping_is_reported(tmp_path: Path) -> None:
    tree(tmp_path)
    src = source(tmp_path)
    _ = [entity async for entity in src.scan()]
    assert any("без разложения в оси" in warning and "VTA" in warning for warning in src.warnings)


async def test_code_mismatch_is_reported(tmp_path: Path) -> None:
    tree(tmp_path)
    src = source(tmp_path, codes={"VTA": "games"})
    _ = [entity async for entity in src.scan()]
    assert any("код VTA" in warning and "games" in warning for warning in src.warnings)


async def test_missing_code_is_reported(tmp_path: Path) -> None:
    folder = tmp_path / "Owner" / "Video" / "Treat" / "Anime" / "Berserk"
    folder.mkdir(parents=True)
    (folder / "a_1738099584068.mp4").write_bytes(b"x")
    src = source(tmp_path)
    entities = [entity async for entity in src.scan()]
    assert len(entities) == 1
    assert any("нет кода" in warning for warning in src.warnings)


async def test_short_path_is_accepted_with_sparse_axes(tmp_path: Path) -> None:
    folder = tmp_path / "Owner" / "Video"
    folder.mkdir(parents=True)
    (folder / "multi-characters.mp4").write_bytes(b"x")
    src = source(tmp_path)
    entities = [entity async for entity in src.scan()]
    assert len(entities) == 1, "эдит по нескольким персонажам лежит в родительской папке"
    entity = entities[0]
    owner, media, title = (
        entity.facets["owner"][0],
        entity.facets["media"][0],
        entity.facets["title"][0],
    )
    assert isinstance(owner, CategoricalValue) and owner.value == "Owner"
    assert isinstance(media, CategoricalValue) and media.value == "Video"
    assert "section" not in entity.facets, "недостающие уровни — разреженность"
    assert isinstance(title, CategoricalValue) and title.value == "multi-characters"
    assert any("короткий путь" in warning for warning in src.warnings)


async def test_short_path_can_be_forbidden(tmp_path: Path) -> None:
    folder = tmp_path / "Owner" / "Video"
    folder.mkdir(parents=True)
    (folder / "x_1738099584068.mp4").write_bytes(b"x")
    src = source(tmp_path, allow_short=False)
    assert [entity async for entity in src.scan()] == []
    assert any("уровней каталогов" in warning for warning in src.warnings)


async def test_deep_path_is_still_reported(tmp_path: Path) -> None:
    folder = tmp_path / "Owner" / "Video" / "Treat" / "Anime" / "VTA Berserk" / "extra"
    folder.mkdir(parents=True)
    (folder / "x.mp4").write_bytes(b"x")
    src = source(tmp_path)
    assert [entity async for entity in src.scan()] == []
    assert any("глубже ожидаемого" in warning for warning in src.warnings)


async def test_codes_are_stripped_and_counted(tmp_path: Path) -> None:
    tree(tmp_path)
    src = source(tmp_path)
    entities = [entity async for entity in src.scan()]
    title = entities[0].facets["title"][0]
    assert isinstance(title, CategoricalValue) and title.value == "Berserk"
    assert src.stripped == 1
    assert src.stripped_examples == ["VTA Berserk → Berserk"]


async def test_codes_can_be_kept(tmp_path: Path) -> None:
    tree(tmp_path)
    src = source(tmp_path, strip_codes=False)
    entities = [entity async for entity in src.scan()]
    title = entities[0].facets["title"][0]
    assert isinstance(title, CategoricalValue), "фасет title — категориальное значение"
    assert title.value == "VTA Berserk", "флаг отключает чистку"
    assert "code" not in entities[0].facets
    assert src.stripped == 0
    assert any("чистка легаси-кодов отключена" in warning for warning in src.warnings)


async def test_sparse_author_when_filename_has_no_author(tmp_path: Path) -> None:
    tree(tmp_path, name="plain-clip.mp4")
    entity = await anext(source(tmp_path).scan())
    assert "author" not in entity.facets, "нет автора — нет фасета, а не пустое значение"
    assert "taken_at" not in entity.facets


async def test_unknown_suffix_is_ignored(tmp_path: Path) -> None:
    tree(tmp_path)
    (tmp_path / "Owner" / "Video" / "Treat" / "Anime" / "VTA Berserk" / "notes.txt").write_text("x")
    assert len([entity async for entity in source(tmp_path).scan()]) == 1


async def test_hash_changes_with_content(tmp_path: Path) -> None:
    tree(tmp_path)
    first = await anext(source(tmp_path).scan())
    path = next((tmp_path / "Owner").rglob("*.mp4"))
    path.write_bytes(b"other-bytes")
    second = await anext(source(tmp_path).scan())

    assert first.id == second.id, "id зависит от пути, а не содержимого"
    assert first.origin is not None and second.origin is not None
    assert first.origin.content_hash != second.origin.content_hash


def test_parse_filename_variants() -> None:
    author, taken = parse_filename("gutsu__2025-01-29-00-26-24_1738099584068")
    assert author == "gutsu"
    assert taken == pytest.approx(1738099584.068)

    # 19-значный id соцсети похож на наносекунды, но даёт 2191 год:
    # правдоподобие важнее разрядности, поэтому дата не материализуется.
    author, taken = parse_filename("Snaptik.app_6995811764617202945")
    assert author == "Snaptik.app"
    assert taken is None

    assert parse_filename("plain-name") == (None, None)


def test_partial_hash_detects_content_change(tmp_path: Path) -> None:
    path = tmp_path / "f.bin"
    path.write_bytes(b"a" * 10 + b"b" * 10)
    before = partial_hash(path)
    path.write_bytes(b"a" * 10 + b"c" * 10)
    assert partial_hash(path) != before


def test_plugin_manifest() -> None:
    manifest = plugin()
    assert manifest["requires_contract"] == ">=8,<9"
    assert callable(manifest["factory"])


@pytest.mark.parametrize("options", [{}, {"root": "/tmp"}])
def test_create_requires_root_and_source_id(options: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        create(options)


def test_epoch_outside_plausible_range_is_ignored() -> None:
    """10-значное число — не обязательно время: 7075073325 дало бы 2194 год."""
    from agora_source_filesystem import epoch_to_seconds

    assert epoch_to_seconds("1738099584") == 1738099584.0
    assert epoch_to_seconds("1738099584068") == 1738099584.068
    assert epoch_to_seconds("7075073325") is None
    assert epoch_to_seconds("1") is None, "слишком короткое — не время"


def test_parse_filename_drops_implausible_timestamp() -> None:
    author, taken = parse_filename("someone_7075073325")
    assert author == "someone"
    assert taken is None, "неправдоподобная дата не материализуется"


async def test_deep_path_can_be_allowed(tmp_path: Path) -> None:
    folder = tmp_path / "Owner" / "Video" / "Treat" / "Anime" / "VTA Berserk" / "extra"
    folder.mkdir(parents=True)
    (folder / "x.mp4").write_bytes(b"x")
    src = source(tmp_path, allow_deep=True)
    entities = [entity async for entity in src.scan()]
    assert len(entities) == 1, "профиль сам решит, что делать с редкой глубиной"
    title = entities[0].facets["title"][0]
    assert isinstance(title, CategoricalValue) and title.value == "Berserk"
    assert any("лишние уровни: extra" in warning for warning in src.warnings)


async def test_text_axes_replace_scalars(tmp_path: Path) -> None:
    tree(tmp_path)
    src = source(tmp_path, text_axes=True)
    entity = await anext(src.scan())
    assert entity.scalars == {}, "скаляры уходят, когда включены текстовые оси"
    path_value = entity.facets["path"][0]
    assert isinstance(path_value, TextValue)
    assert path_value.value.startswith("Owner/Video/")


async def test_codes_are_stripped_on_every_level(tmp_path: Path) -> None:
    """ADR-0047: код снимается со всех уровней, а не только с title."""
    folder = tmp_path / "Video" / "V Treat" / "VT Anime"
    folder.mkdir(parents=True)
    (folder / "f.mp4").write_bytes(b"x")
    src = source(
        tmp_path,
        levels=("collection", "section", "title"),
        text_axes=True,
        code_axis="code",
    )
    entity = await anext(src.scan())
    values = {
        axis: [getattr(item, "value", None) for item in facets]
        for axis, facets in entity.facets.items()
    }
    assert values["section"] == ["Treat"]
    assert values["title"] == ["Anime"]
    assert values["code"] == ["VT"]
    assert values["collection"] == ["Video"]


async def test_single_letter_code_is_a_code(tmp_path: Path) -> None:
    """«V» — код (Video), а не часть названия."""
    folder = tmp_path / "Video" / "V Treat" / "Anime"
    folder.mkdir(parents=True)
    (folder / "f.mp4").write_bytes(b"x")
    src = source(
        tmp_path,
        levels=("collection", "section", "title"),
        text_axes=True,
        code_axis="code",
    )
    entity = await anext(src.scan())
    values = {
        axis: [getattr(item, "value", None) for item in facets]
        for axis, facets in entity.facets.items()
    }
    assert values["section"] == ["Treat"]
    assert values["code"] == ["V"]
