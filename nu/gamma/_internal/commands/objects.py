"""CLI: схема и объекты — без доменной логики, только вызовы ядра."""

from __future__ import annotations

import argparse
import sys

from axislar_core.contracts import AxisDefinition, EntityId, ScalarDefinition

from nu.gamma._internal.commands.common import (
    build_entity,
    build_query,
    journal_for,
    print_errors,
)
from nu.gamma._internal.commands.config import render_config_state, render_result, render_schema
from nu.psi.contracts.alpha import Config
from nu.psi.contracts.beta import ensure_writable, make_entry
from nu.psi.product import Product


async def run_schema(args: argparse.Namespace, product: Product) -> int:
    """Показать схему или добавить ось/скаляр."""
    if args.command == "schema-show":
        print(render_schema(await product.core.schema(), args.json))
        return 0
    if args.command == "schema-add-axis":
        axis = AxisDefinition(
            name=args.name,
            kind=args.kind,
            multi=args.multi,
            target=args.target,
            strict=args.strict,
            values=tuple(args.value),
        )
        errors = await product.core.add_axis(axis)
        if errors:
            print_errors(errors)
            return 2
        print(f"axis {axis.name} added")
        return 0
    scalar = ScalarDefinition(name=args.name, searchable=args.searchable)
    errors = await product.core.add_scalar(scalar)
    if errors:
        print_errors(errors)
        return 2
    print(f"scalar {scalar.name} added")
    print(
        "note: скаляры устарели (ADR-0044) — текстовые оси name/path/filename "
        "заменяют их; см. agoralar migrate scalars",
        file=sys.stderr,
    )
    return 0


async def run_put(args: argparse.Namespace, product: Product, config: Config) -> int:
    """Записать объект из аргументов и отметить это в журнале."""
    ensure_writable(config.mode)
    entity = await build_entity(await product.core.schema(), args, product)
    before = await product.core.get(entity.id)
    errors = await product.core.upsert(entity)
    if errors:
        print_errors(errors)
        return 2
    after = await product.core.get(entity.id)
    journal_for(config).append([make_entry("put", before, after)])
    print(f"stored {entity.id}")
    return 0


async def run_show(args: argparse.Namespace, product: Product) -> int:
    found = await product.core.get(EntityId(args.id))
    if found is None:
        print(f"not found: {args.id}", file=sys.stderr)
        return 1
    print(found.model_dump_json(indent=2) if args.json else found.model_dump_json())
    return 0


async def run_query(args: argparse.Namespace, product: Product) -> int:
    print(render_result(await product.core.query(build_query(args)), args.json))
    return 0


async def run_config_show(args: argparse.Namespace, config: Config) -> int:
    print(render_config_state(config, args.config))
    return 0
