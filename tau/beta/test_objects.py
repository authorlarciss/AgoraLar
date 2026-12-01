def test_title_falls_back_to_text_axis() -> None:
    """После перехода на оси название живёт фасетом, а не скаляром (ADR-0044)."""
    from axislar_core.contracts import Entity, EntityId, TextValue

    from nu.beta.public.objects import row_of

    entity = Entity(
        id=EntityId("e-1"),
        kind="video",
        facets={"name": (TextValue(value="Berserk"),)},
    )
    assert row_of(entity).title == "Berserk"


def test_title_prefers_scalar_for_old_data() -> None:
    from axislar_core.contracts import Entity, EntityId, TextValue

    from nu.beta.public.objects import row_of

    entity = Entity(
        id=EntityId("e-2"),
        kind="video",
        scalars={"title": "Старое имя"},
        facets={"name": (TextValue(value="Новое"),)},
    )
    assert row_of(entity).title == "Старое имя"


async def test_sorting_by_axis_puts_missing_last() -> None:
    """Сортировка по оси — продукт, до пагинации; пустые значения в конце."""
    from axislar_core.contracts import (
        AxisDefinition,
        AxisKind,
        Entity,
        EntityId,
        FacetValue,
        Query,
        TextValue,
        build_core,
    )

    from nu.beta.public.objects import list_objects

    core = build_core()
    await core.add_axis(AxisDefinition(name="name", kind=AxisKind.TEXT, sortable=True))
    for entity_id, name in (("b", "beta"), ("a", "alpha"), ("c", None)):
        facets: dict[str, tuple[FacetValue, ...]] = (
            {"name": (TextValue(value=name),)} if name else {}
        )
        await core.upsert(Entity(id=EntityId(entity_id), kind="note", facets=facets))
    page = await list_objects(core.storage, Query(), sort="name")
    assert [row.id for row in page.rows] == ["a", "b", "c"]
    page = await list_objects(core.storage, Query(), sort="name:desc")
    assert [row.id for row in page.rows] == ["b", "a", "c"], "пустые остаются в конце"


async def test_bad_sort_is_rejected() -> None:
    import pytest
    from axislar_core.contracts import Query, build_core

    from nu.beta.public.objects import list_objects

    core = build_core()
    with pytest.raises(ValueError, match="sort="):
        await list_objects(core.storage, Query(), sort="name:sideways")
