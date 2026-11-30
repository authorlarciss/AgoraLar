"""Проекция модели в линейное дерево: план, неоднозначности, запись (ADR-0035 §6)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from axislar_core.contracts import CategoricalValue, Entity, EntityId

from nu.beta.public.tree_export import plan_tree_export, slugify


def entity(name: str, **facets: tuple[str, ...]) -> Entity:
    return Entity(
        id=EntityId("11111111-2222-3333-4444-555555555555"),
        kind="skill",
        scalars={"name": name},
        facets={
            axis: tuple(CategoricalValue(value=value) for value in values)
            for axis, values in facets.items()
        },
    )


def test_paths_follow_axes_and_name(tmp_path: Path) -> None:
    plan = plan_tree_export(
        [entity("Fireball", zone=("combat",), title=("fire",))], ["zone", "title"]
    )
    assert [entry.path for entry in plan.entries] == ["combat/fire/Fireball--11111111.json"]
    payload = json.loads(plan.files["11111111-2222-3333-4444-555555555555"])
    assert payload["kind"] == "skill"
    assert payload["facets"]["zone"] == ["combat"]


def test_missing_axis_goes_to_none_bucket() -> None:
    plan = plan_tree_export([entity("Loose", zone=("combat",))], ["zone", "title"])
    assert plan.entries[0].path == "combat/_none/Loose--11111111.json"


@pytest.mark.parametrize(
    ("policy", "paths", "skipped"),
    [
        ("first", ["combat/Multi--11111111.json"], 0),
        ("all", ["combat/Multi--11111111.json", "magic/Multi--11111111.json"], 0),
        ("error", [], 1),
    ],
)
def test_multi_policies(policy: str, paths: list[str], skipped: int) -> None:
    plan = plan_tree_export([entity("Multi", zone=("combat", "magic"))], ["zone"], multi=policy)
    assert [entry.path for entry in plan.entries] == paths
    assert len(plan.skipped) == skipped
    assert plan.ambiguous[0].axis == "zone"
    assert plan.ambiguous[0].values == ("combat", "magic")


def test_unknown_policy_is_rejected() -> None:
    with pytest.raises(ValueError, match="multi"):
        plan_tree_export([], ["zone"], multi="sometimes")


def test_name_falls_back_to_filename_then_id() -> None:
    without_name = Entity(
        id=EntityId("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"),
        kind="file",
        scalars={"filename": "clip.mp4"},
    )
    plan = plan_tree_export([without_name], [])
    assert plan.entries[0].path == "clip.mp4--aaaaaaaa.json"


def test_same_slug_gets_distinct_files() -> None:
    first = entity("Same", zone=("a",))
    second = Entity(
        id=EntityId("99999999-2222-3333-4444-555555555555"),
        kind="skill",
        scalars={"name": "Same"},
        facets={"zone": (CategoricalValue(value="a"),)},
    )
    paths = [entry.path for entry in plan_tree_export([first, second], ["zone"]).entries]
    assert paths == ["a/Same--11111111.json", "a/Same--99999999.json"], (
        "id в имени снимает коллизию"
    )


def test_slugify_is_file_safe() -> None:
    assert slugify("Fireball / level 2") == "Fireball-level-2"
    assert slugify("...") == "object"


def test_as_dict_and_summary_report_counts() -> None:
    item = entity("Multi", zone=("combat", "magic"))
    plan = plan_tree_export([item], ["zone"], multi="error")
    data = plan.as_dict()
    assert data["files"] == 0, "объект с отказом не попадает в файлы"
    assert data["skipped"] == [item.id]
    assert "пропущено: 1" in plan.summary()


def test_same_entity_twice_gets_suffix() -> None:
    item = entity("Same", zone=("a",))
    plan = plan_tree_export([item, item], ["zone"])
    assert [entry.path for entry in plan.entries] == [
        "a/Same--11111111.json",
        "a/Same--11111111-2.json",
    ]


def test_render_tree_writes_payloads(tmp_path: Path) -> None:
    from nu.beta.public.tree_export import render_tree

    plan = plan_tree_export([entity("Fireball", zone=("combat",))], ["zone"])
    written = render_tree(plan, tmp_path / "out")
    assert len(written) == 1
    payload = json.loads(Path(str(written[0])).read_text(encoding="utf-8"))
    assert payload["scalars"]["name"] == "Fireball"
