"""Модуль CLI: переход viewer → internal, копирование с проверкой (ADR-0034)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from nu.psi.contracts.beta import apply_copy, plan_copy
from nu.psi.product import Product


async def run_copy(args: argparse.Namespace, product: Product) -> int:
    """Отчёт о копировании; само копирование — только по `--apply`."""
    source = Path(args.source)
    if not source.is_dir():
        print(f"error: источник {source} не каталог", file=sys.stderr)
        return 2
    entities = await product.core.storage.list_entities()
    plan = plan_copy(entities, source, Path(args.target))
    print(plan.summary())
    for key in plan.missing:
        print(f"warning: файла нет на месте: {key}", file=sys.stderr)
    if args.json:
        print(json.dumps(plan.as_dict(), ensure_ascii=False, indent=2))
    if not args.apply:
        print("dry run: копия не делалась (нужен --apply)")
        return 0
    if not plan.fits and not args.force:
        print(
            "error: места не хватает — освободите место, укажите другой --target "
            "или используйте --move после подтверждения",
            file=sys.stderr,
        )
        return 2
    if args.move and not args.confirm_move:
        print(
            "error: --move удаляет файлы источника; нужно подтверждение --confirm-move",
            file=sys.stderr,
        )
        return 2
    result = apply_copy(plan, move=args.move)
    print(result.summary())
    for failure in result.failed:
        print(f"error: {failure}", file=sys.stderr)
    return 2 if result.failed else 0
