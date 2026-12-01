"""Модуль CLI: материализация модели в файлы (ADR-0035)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from nu.psi.contracts.beta import (
    apply_blobs,
    apply_materialize,
    plan_blobs,
    plan_materialize,
    read_notes,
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


async def run_materialize(args: argparse.Namespace, product: Product) -> int:
    """Записать заметки и зеркала во внутреннее хранилище проекта."""
    entities = await product.core.storage.list_entities()
    plan = plan_materialize(entities, views=_views(args.view))
    print(plan.summary())
    if not args.apply:
        for note in plan.notes[:10]:
            print(f"  notes/{note.path}")
        print("dry run: ничего не записано (нужен --apply)")
        return 0
    data_dir = Path(product.base) if args.data is None else Path(args.data)
    if args.blobs:
        blobs = plan_blobs(entities)
        written = await apply_blobs(blobs, product.core.storage, data_dir)
        print(f"медиа: {len(blobs)} ссылок, выгружено файлов: {len(written)}")
    created = apply_materialize(plan, data_dir)
    print(f"записано заметок: {len(created)} в {data_dir / 'notes'}")
    print(f"заметок в хранилище: {len(read_notes(data_dir))}")
    for name in plan.views:
        print(f"зеркало {name}: {data_dir / 'views' / name}")
    if not args.apply:  # pragma: no cover - защита от будущих правок
        print("unreachable", file=sys.stderr)
    return 0
