"""Модуль CLI: правка и журнал."""

from __future__ import annotations

import argparse
import sys

from axislar_core.contracts import (
    Query,
)

from nu.gamma._internal.commands.common import (
    CliError,
    _split_values,
    journal_for,
    print_errors,
)
from nu.psi.contracts.alpha import Config
from nu.psi.contracts.beta import (
    FacetPatch,
    JournalError,
    ensure_writable,
    journaled_patch,
    undo_last,
)
from nu.psi.contracts.iota import (
    parse_filter,
)
from nu.psi.product import Product


def build_patches(args: argparse.Namespace) -> list[FacetPatch]:
    """Операции из аргументов `patch`: set/add/unset."""
    patches: list[FacetPatch] = []
    for token in args.set:
        axis, _, raw = token.partition("=")
        patches.append(FacetPatch(axis=axis, mode="set", values=tuple(_split_values(raw))))
    for token in args.add:
        axis, _, raw = token.partition("=")
        patches.append(FacetPatch(axis=axis, mode="add", values=tuple(_split_values(raw))))
    for axis in args.unset:
        patches.append(FacetPatch(axis=axis, mode="unset"))
    if not patches:
        raise CliError("нужен хотя бы один из --set, --add, --unset")
    return patches


async def run_patch(args: argparse.Namespace, product: Product, config: Config) -> int:
    """Массовая правка: dry-run по умолчанию, журнал — только на `--apply`."""
    if args.apply:
        ensure_writable(config.mode)
    patches = build_patches(args)
    query = Query(all=tuple(parse_filter(token) for token in args.filter))
    result = await product.core.query(query)
    if not result.ids:
        print("ничего не найдено")
        return 0
    print(f"объектов под фильтром: {result.total}")

    if not args.apply:
        print("dry-run: ничего не записано (--apply, чтобы применить)")
        return 0

    outcome = await journaled_patch(
        product.core.storage,
        journal_for(config),
        result.ids,
        patches,
        force=args.force,
    )
    print(f"изменено: {len(outcome.changed)}, конфликтов: {len(outcome.conflicts)}")
    if outcome.skipped:
        axes = sorted({axis for _, axis in outcome.skipped})
        print(
            "пропущено (фасет принадлежит источнику): "
            + ", ".join(axes)
            + " · перезаписать можно с --force"
        )
    for conflict in outcome.conflicts[:10]:
        print(f"  конфликт: {conflict}")
    if outcome.errors and not outcome.changed:
        print_errors(list(outcome.errors))
        return 2
    return 0


async def run_undo(args: argparse.Namespace, product: Product, config: Config) -> int:
    """Откат последних журнальных правок."""
    ensure_writable(config.mode)
    journal = journal_for(config)
    done = 0
    for _ in range(max(1, args.steps)):
        try:
            entry = await undo_last(product.core.storage, journal)
        except JournalError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
        if entry is None:
            break
        done += 1
        print(f"отменено: {entry.kind} {entry.entity_id}")
    if not done:
        print("журнал пуст — откатывать нечего")
        return 0
    print(f"откачено записей: {done}")
    return 0
