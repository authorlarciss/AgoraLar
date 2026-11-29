"""CLI: экспорт симлинков и отчёт visualize."""

from __future__ import annotations

import argparse

from nu.gamma._internal.commands.common import source_root_from_config
from nu.gamma._internal.export import apply_export, plan_export, render_plan
from nu.psi.contracts.alpha import Config
from nu.psi.product import Product


async def run_export(args: argparse.Namespace, product: Product, config: Config) -> int:
    group_by = [piece.strip() for piece in args.group_by.split(",") if piece.strip()]
    entities = await product.core.storage.list_entities()
    plan = plan_export(
        entities,
        group_by,
        output_root=args.output,
        source_root=args.source_root or source_root_from_config(config),
        multi=args.multi,
        name_scalar=args.name_scalar,
    )
    print(render_plan(plan))
    if not args.apply:
        print("dry-run: ссылки не созданы (--apply, чтобы применить)")
        return 0
    result = apply_export(plan, force=args.force, hardlink=args.hardlink)
    print(
        f"created {result.created}, existing {result.existing}, conflicts {len(result.conflicts)}"
    )
    for conflict in result.conflicts[:10]:
        print(f"  конфликт: {conflict} уже существует и указывает в другое место")
    return 0


async def run_visualize(args: argparse.Namespace, product: Product) -> int:
    from nu.gamma._internal.visualize import collect, render

    schema = await product.core.schema()
    entities = await product.core.storage.list_entities(include_deleted=True)
    artifacts = await product.core.storage.list_artifacts()
    report = collect(product.store, schema, entities, artifacts)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(render(report), encoding="utf-8")
    print(f"report {args.output}: {report.total} объектов, {len(report.axes)} осей")
    return 0
