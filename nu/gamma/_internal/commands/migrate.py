"""Модуль CLI: миграция скаляров в оси (ADR-0044)."""

from __future__ import annotations

import argparse
import json
import sys

from nu.beta.public.migrate import (
    apply_scalar_migration,
    plan_scalar_migration,
    rewrite_entity,
)
from nu.psi.product import Product


def _mapping(args: argparse.Namespace) -> dict[str, str] | None:
    if not args.map:
        return None
    table: dict[str, str] = {}
    for item in args.map:
        scalar, separator, axis = item.partition("=")
        if not separator or not scalar.strip() or not axis.strip():
            raise SystemExit(f"error: bad --map {item!r}, expected scalar=axis")
        table[scalar.strip()] = axis.strip()
    return table


async def run_migrate(args: argparse.Namespace, product: Product) -> int:
    """Показать план переноса и, по `--apply`, выполнить его."""
    storage = product.core.storage
    schema = await product.core.schema()
    entities = await storage.list_entities()
    plan = plan_scalar_migration(entities, schema, _mapping(args))
    print(plan.summary())
    for conflict in plan.conflicts:
        print(f"error: {conflict}", file=sys.stderr)
    if args.json:
        print(json.dumps(plan.as_dict(), ensure_ascii=False, indent=2))
    if plan.conflicts:
        return 2
    if not args.apply:
        print("dry run: ничего не изменено (нужен --apply)")
        return 0

    for axis in apply_scalar_migration(plan):
        errors = await product.core.add_axis(axis)
        if errors:
            for error in errors:
                print(f"error: {error.detail}", file=sys.stderr)
            return 2
    changed = 0
    for entity in entities:
        if not entity.scalars:
            continue
        updated = rewrite_entity(entity, plan.moves)
        errors = await storage.upsert(updated, expected_rev=entity.rev)
        if errors:
            for error in errors:
                print(f"error: {error.detail}", file=sys.stderr)
            return 2
        changed += 1
    print(f"перенесено объектов: {changed}")
    return 0
