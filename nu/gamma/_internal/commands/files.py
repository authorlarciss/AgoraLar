"""Модуль CLI: двусторонняя склейка файлов и модели (ADR-0035 §7).

Правки человека в `notes/` забираются в модель (`reindex`), затем модель
материализуется обратно в файлы (`materialize`). Одна команда закрывает петлю
`project init → materialize → правка → reindex`, не требуя помнить порядок.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from nu.psi.contracts.beta import (
    apply_blobs,
    apply_materialize,
    plan_blobs,
    plan_materialize,
    plan_reindex,
    read_notes_with_text,
)
from nu.psi.product import Product


def _views(raw: list[str]) -> dict[str, list[str]]:
    views: dict[str, list[str]] = {}
    for item in raw:
        name, separator, axes = item.partition("=")
        if not separator:
            raise SystemExit(f"error: bad --view {item!r}, expected name=axis,axis")
        views[name.strip()] = [axis.strip() for axis in axes.split(",") if axis.strip()]
    return views


async def run_files_sync(args: argparse.Namespace, product: Product) -> int:
    """Прочитать заметки в модель, затем записать модель обратно в файлы."""
    data_dir = Path(product.base) if args.data is None else Path(args.data)
    notes = read_notes_with_text(data_dir)
    schema = await product.core.schema()
    entities = await product.core.storage.list_entities()
    plan = plan_reindex(notes, entities, schema)
    print(f"reindex: {plan.summary()}")
    for note, targets in plan.broken_by_note().items():
        listed = ", ".join(targets)
        print(f"warning: {note}: не разрешены {len(targets)} ссылок: {listed}", file=sys.stderr)
    if not args.apply:
        print("dry run: модель и файлы не изменены (нужен --apply)")
        return 0

    failed = 0
    for entity in plan.updates:
        current = await product.core.storage.get(entity.id)
        errors = await product.core.storage.upsert(
            entity, expected_rev=current.rev if current is not None else None
        )
        if errors:
            failed += 1
            for error in errors:
                print(f"error: {error.detail}", file=sys.stderr)
    if failed:
        return 2

    fresh = await product.core.storage.list_entities()
    material = plan_materialize(fresh, views=_views(args.view))
    written = apply_materialize(material, data_dir)
    print(f"materialize: {material.summary()}; записано заметок: {len(written)}")
    if args.blobs:
        blobs = plan_blobs(fresh)
        dropped = await apply_blobs(blobs, product.core.storage, data_dir)
        print(f"медиа: {len(blobs)} ссылок, выгружено файлов: {len(dropped)}")
    return 0
