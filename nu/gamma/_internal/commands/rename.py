"""Модуль CLI: переименование объекта и всех ссылок (ADR-0036)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from nu.psi.contracts.beta import apply_rename, plan_rename, read_notes_with_text
from nu.psi.product import Product


async def run_rename(args: argparse.Namespace, product: Product) -> int:
    """Показать план переименования и, по `--apply`, выполнить его."""
    entity = await product.core.storage.get(args.id)
    if entity is None:
        print(f"error: объект {args.id} не найден", file=sys.stderr)
        return 2
    data_dir = Path(product.base) if args.data is None else Path(args.data)
    notes = read_notes_with_text(data_dir)
    plan = plan_rename(entity, args.name, notes)
    print(plan.summary())
    for path in plan.ambiguous:
        print(f"warning: имя уже встречается в {path}", file=sys.stderr)
    if not args.apply:
        print("dry run: файлы не изменены (нужен --apply)")
        return 0
    written = apply_rename(plan, data_dir)
    errors = await product.core.storage.upsert(
        entity.model_copy(
            update={"facets": {**entity.facets, **plan_note_facets(entity, args.name)}}
        ),
        expected_rev=entity.rev,
    )
    if errors:
        for error in errors:
            print(f"error: {error.detail}", file=sys.stderr)
        return 2
    print(f"переименовано: {args.id} → {args.name}; файлов изменено: {len(written)}")
    return 0


def plan_note_facets(entity: object, new_name: str) -> dict[str, tuple[object, ...]]:
    """Оси имени для записи в модель (name, иначе title)."""
    from axislar_core.contracts import TextValue

    facets = getattr(entity, "facets", {})
    axis = "name" if "name" in facets else "title" if "title" in facets else "name"
    return {axis: (TextValue(value=new_name),)}
