"""Модуль CLI: анализ и экстракция."""

from __future__ import annotations

import argparse
import json
import sys

from axislar_core.contracts import (
    EntityId,
    Query,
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
from nu.psi.contracts.iota import parse_filter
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


async def run_similar(args: argparse.Namespace, product: Product) -> int:
    """Похожие объекты: по id или по тексту."""
    from nu.psi.contracts.beta import (
        IAnalyzer,
        SimilarityUnavailableError,
        similar_entity,
        similar_text,
    )

    where = Query(all=tuple(parse_filter(token) for token in args.filter)) if args.filter else None
    try:
        if args.text is not None:
            name = args.embedder or "hashing"
            analyzer = product.registry.create(name, product.plugins.get(name, {}))
            if not isinstance(analyzer, IAnalyzer):
                raise CliError(f"плагин {name!r} не анализатор-эмбеддер")
            hits = await similar_text(
                product.core.storage,
                name,
                analyzer,
                args.text,
                k=args.k,
                min_score=args.min_score,
                where=where,
            )
        else:
            hits = await similar_entity(
                product.core.storage,
                EntityId(args.id),
                k=args.k,
                min_score=args.min_score,
                where=where,
            )
    except SimilarityUnavailableError as error:
        raise CliError(str(error)) from error
    if args.json:
        print(json.dumps([hit.model_dump() for hit in hits], ensure_ascii=False, indent=2))
    else:
        print(f"# total={len(hits)}")
        for hit in hits:
            print(f"{hit.score:.4f} {hit.id}")
    return 0
