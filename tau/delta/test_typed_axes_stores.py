"""Дата и текст в бэкендах: диапазоны и вхождение (ADR-0044, контракт 8)."""

from __future__ import annotations

import pytest
from axislar_core.contracts import (
    AxisDefinition,
    AxisKind,
    DateValue,
    Entity,
    EntityId,
    Filter,
    IStorageEngine,
    Operator,
    Query,
    StorageSchema,
    TextValue,
)

from nu.beta.public.registry import PluginRegistry
from nu.psi.contracts.mu import KERNEL_CONTRACT_VERSION


def engine_for(tmp_path: object, name: str) -> IStorageEngine:
    from pathlib import Path

    registry = PluginRegistry(core_contract=KERNEL_CONTRACT_VERSION)
    path = Path(str(tmp_path)) / f"vault-{name}"
    options = {"path": str(path)} if name == "json" else {"path": str(path) + ".sqlite3"}
    engine = registry.create(name, options)
    assert isinstance(engine, IStorageEngine)
    return engine


@pytest.mark.parametrize("store", ["json", "sqlite"])
async def test_date_range_and_text_contains(tmp_path: object, store: str) -> None:
    engine = engine_for(tmp_path, store)
    schema = StorageSchema(
        axes=(
            AxisDefinition(name="created", kind=AxisKind.DATE),
            AxisDefinition(name="name", kind=AxisKind.TEXT, sortable=True),
        )
    )
    for axis in schema.axes:
        assert await engine.add_axis(axis) == []
    await engine.bulk_upsert(
        [
            Entity(
                id=EntityId("v-1"),
                kind="video",
                facets={
                    "created": (DateValue(value=1735689600.0),),
                    "name": (TextValue(value="Berserk edit"),),
                },
            ),
            Entity(
                id=EntityId("v-2"),
                kind="video",
                facets={
                    "created": (DateValue(value=1700000000.0),),
                    "name": (TextValue(value="Eva"),),
                },
            ),
        ]
    )

    window = Query(all=(Filter(axis="created", op=Operator.GT, values=(1735000000.0,)),))
    assert (await engine.query(window)).ids == ("v-1",)

    text = Query(all=(Filter(axis="name", op=Operator.CONTAINS, values=("Berserk",)),))
    assert (await engine.query(text)).ids == ("v-1",)
