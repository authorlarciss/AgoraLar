"""Модуль CLI: анализ и экстракция."""

from __future__ import annotations

import argparse
import sys

from axislar_core.contracts import (
    EntityId,
)

from nu.gamma._internal.commands.common import (
    CliError,
    parse_options,
    print_errors,
)
from nu.psi.contracts.alpha import Config
from nu.psi.contracts.beta import (
    sync_now,
)
from nu.psi.product import Product


async def run_extract(args: argparse.Namespace, product: Product, config: Config) -> int:
    """Извлечь факты из артефакта объекта экстрактором (6.1)."""
    from nu.psi.contracts.alpha import PluginKind
    from nu.psi.contracts.beta import extract_facts

    extractors = [
        manifest for manifest in product.registry.available if manifest.kind is PluginKind.EXTRACTOR
    ]
    if not extractors:
        raise CliError("нет установленных экстракторов (вид плагина extractor)")
    if args.extractor:
        manifest = product.registry.get(args.extractor)
        if manifest.kind is not PluginKind.EXTRACTOR:
            raise CliError(f"plugin {args.extractor!r} не экстрактор")
    else:
        manifest = extractors[0]

    extractor = manifest.factory(config.plugin_options_for(manifest.name))
    result = await extract_facts(
        product.core.storage,
        EntityId(args.id),
        extractor,
        plugin_name=manifest.name,
        role=args.role,
        write=args.apply,
    )
    if result.facts:
        print("факты: " + ", ".join(f"{name}={value}" for name, value in result.facts.items()))
    if result.applied:
        print("применено: " + ", ".join(result.applied))
    for name, reason in result.skipped:
        print(f"пропущено {name}: {reason}", file=sys.stderr)
    if result.errors:
        print_errors(list(result.errors))
        return 2
    if not args.apply:
        print("dry-run: ничего не записано (--apply, чтобы применить)")
    return 0


async def run_analyze(args: argparse.Namespace, product: Product, config: Config) -> int:
    """Производные артефакты: входная роль → роль, названная анализатором."""
    manifest = product.registry.get(args.analyzer)
    options: dict[str, object] = config.plugin_options_for(args.analyzer)
    options.update(parse_options(args.option))
    analyzer = manifest.factory(options)

    from nu.psi.contracts.beta import IAnalyzer

    if not isinstance(analyzer, IAnalyzer):
        raise CliError(f"plugin {args.analyzer!r} is not an analyzer")

    from nu.psi.contracts.beta import AnalyzeStatus, analyze_entity

    entities = await product.core.storage.list_entities()
    analyzed = skipped_type = up_to_date = 0
    for entity in entities:
        result = await analyze_entity(
            product.core.storage,
            entity.id,
            analyzer,
            plugin_name=args.analyzer,
            input_role=args.input_role,
            output_role=args.output_role,
            force=args.force,
            apply=args.apply,
            at=sync_now(),
        )
        if result.status is AnalyzeStatus.ANALYZED:
            analyzed += 1
        elif result.status is AnalyzeStatus.WRONG_TYPE:
            skipped_type += 1
        elif result.status is AnalyzeStatus.UP_TO_DATE:
            up_to_date += 1
        elif result.status is AnalyzeStatus.MISSING_ARTIFACT:
            print(
                f"warning: artifact is missing for {entity.id}",
                file=sys.stderr,
            )

    print(f"analyzer: {analyzer.describe()}")
    print(
        f"scanned: {len(entities)}; analyzed: {analyzed}; "
        f"skipped by media type: {skipped_type}; up to date: {up_to_date}"
    )
    if not args.apply:
        print("dry run: use --apply to write changes")
    else:
        print(f"applied: {analyzed}")
    return 0
