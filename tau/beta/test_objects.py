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
