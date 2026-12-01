"""Модуль CLI: перечитать заметки хранилища в модель (ADR-0035 §7)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from nu.psi.contracts.beta import plan_reindex, read_notes_with_text
from nu.psi.product import Product


async def run_reindex(args: argparse.Namespace, product: Product) -> int:
    """Сравнить файлы с моделью и, по `--apply`, записать изменения."""
    data_dir = Path(product.base) if args.data is None else Path(args.data)
    notes = read_notes_with_text(data_dir)
    if not notes:
        print(f"заметок не найдено: {data_dir / 'notes'}")
        return 0
    schema = await product.core.schema()
    entities = await product.core.storage.list_entities()
    plan = plan_reindex(notes, entities, schema)
    print(plan.summary())
    for note, targets in plan.broken_by_note().items():
        listed = ", ".join(targets)
        print(f"warning: {note}: не разрешены {len(targets)} ссылок: {listed}", file=sys.stderr)
    for path in plan.unknown:
        print(f"warning: {path}: заметка без известного id (пропущена)", file=sys.stderr)
    if not args.apply:
        print("dry run: модель не изменена (нужен --apply)")
        return 0
    failed = 0
    for entity in plan.updates:
        current = await product.core.storage.get(entity.id)
        expected = current.rev if current is not None else None
        errors = await product.core.storage.upsert(entity, expected_rev=expected)
        if errors:
            failed += 1
            for error in errors:
                print(f"error: {error.detail}", file=sys.stderr)
    print(f"обновлено объектов: {len(plan.updates) - failed}")
    return 2 if failed else 0
