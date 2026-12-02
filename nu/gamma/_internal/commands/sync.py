"""Модуль CLI: синхронизация."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from axislar_core.contracts import (
    ActionKind,
    IStorageEngine,
    SyncPlan,
    SyncPolicy,
    apply_plan,
    collect_dangling,
    plan_sync,
)

from nu.gamma._internal.commands.common import (
    CliError,
    parse_options,
)
from nu.psi.contracts.alpha import Config
from nu.psi.contracts.beta import (
    ProfiledSource,
    SyncState,
    load_state,
    record_sync,
    save_state,
    state_path_for,
    sync_now,
    validate_profile,
)
from nu.psi.product import Product


def _sync_options(args: argparse.Namespace, config: Config) -> dict[str, object]:
    """Настройки источника: секция конфига, аргументы CLI, затем `--option`.

    Плагин-источник сам знает свои параметры (файловое дерево, DSN, URL),
    поэтому продукт не перечисляет их: конфиг даёт базу, явные флаги её
    уточняют, `--option` перекрывает всё.
    """
    options: dict[str, object] = config.source_options_for(args.source)
    if args.root is not None:
        options["root"] = str(args.root)
    if args.source_id is not None:
        options["source_id"] = args.source_id
    if args.levels:
        options["levels"] = [part.strip() for part in args.levels.split(",") if part.strip()]
    if args.code:
        codes: dict[str, str] = {}
        for item in args.code:
            code, separator, section = item.partition("=")
            if not separator:
                raise CliError(f"bad --code {item!r}, expected CODE=section")
            codes[code] = section
        options["codes"] = codes
    if config.profile is not None:
        options.setdefault("strip_codes", config.profile.strip_codes)
        if config.profile.code_axis:
            options.setdefault("code_axis", config.profile.code_axis)
        if config.profile.text_axes:
            options.setdefault("text_axes", True)
        if config.profile.code_axes:
            options.setdefault(
                "code_axes",
                {code: dict(mapping) for code, mapping in config.profile.code_axes.items()},
            )
        if any(zone.extra is not None for zone in config.profile.zones):
            # Редкая глубина описана зоной: источник не должен терять такие
            # объекты до профиля (ADR-0041 §4).
            options.setdefault("allow_deep", True)
    options.update(parse_options(args.option))
    return options


def _state_file(args: argparse.Namespace) -> Path:
    return args.state_file or state_path_for(Path.cwd())


async def _sync_once(args: argparse.Namespace, product: Product, config: Config) -> int:
    """Один прогон: план, отчёт, применение и запись истории."""
    manifest = product.registry.get(args.source)
    options = _sync_options(args, config)
    source = manifest.factory(options)

    from axislar_core.contracts import IEntitySource

    if not isinstance(source, IEntitySource):
        raise CliError(f"plugin {args.source!r} is not an entity source")

    if config.profile is not None:
        profile = config.profile
        if profile.source != args.source:
            raise CliError(
                f"профиль {profile.name!r} описывает источник {profile.source!r}, "
                f"а запущен {args.source!r}"
            )
        validate_profile(profile)
        source = ProfiledSource(source, profile)

    source_id = str(options.get("source_id", ""))
    scanned = [entity async for entity in source.scan()]
    storage = product.core.storage
    existing = await storage.list_entities(include_deleted=True)
    policy = SyncPolicy(source_id=source_id, complete=not args.incomplete)
    plan = plan_sync(scanned, existing, policy)

    state_path = _state_file(args)
    history = load_state(state_path)
    previous = history.get(source_id)

    counts = plan.kinds()
    summary = (
        ", ".join(f"{kind}={count}" for kind, count in sorted(counts.items())) or "нет изменений"
    )
    print(f"source: {source.describe()}")
    print(f"[{sync_now().isoformat(timespec='seconds')}] scanned: {len(scanned)}; plan: {summary}")
    if isinstance(source, ProfiledSource):
        print(source.report.summary())
    stripped = int(getattr(source, "stripped", 0))
    if stripped:
        examples = ", ".join(list(getattr(source, "stripped_examples", []))[:3])
        print(f"коды сняты с названий: {stripped} (например: {examples})")
    if previous is not None:
        print(f"previous: {previous.describe()}")
    for conflict in plan.conflicts:
        print(f"conflict: {conflict.reason} ({conflict.key})", file=sys.stderr)
    for warning in getattr(source, "warnings", ()):
        print(f"warning: {warning}", file=sys.stderr)

    if not args.apply:
        print("dry run: use --apply to write changes")
        return 0

    applied = await apply_plan(storage, plan)
    await _warn_dangling(storage, plan)
    record = SyncState(
        source_id=source_id,
        last_run_at=sync_now(),
        scanned=len(scanned),
        counts=counts,
        conflicts=len(plan.conflicts),
    )
    save_state(state_path, record_sync(history, record))
    print(f"applied: {applied}; state: {state_path}")
    return 0


async def _warn_dangling(storage: IStorageEngine, plan: SyncPlan) -> None:
    """Предупредить, если tombstone из источника оставил висячие ссылки.

    Синхронизация политику удаления не проходит (ADR-0025 ядра): источник —
    владелец фактов, и запрет остановил бы её навсегда. Но молчать нельзя:
    висячая ссылка видна только в карточке и графе, то есть поздно.
    """
    tombstoned = tuple(
        action.entity.id for action in plan.actions if action.kind == ActionKind.TOMBSTONE
    )
    if not tombstoned:
        return
    dangling = await collect_dangling(storage, tombstoned)
    for item in dangling:
        axes = ", ".join(sorted({link.axis for link in item.links}))
        print(
            f"warning: {item.target} удалён, но на него ссылаются "
            f"{len(item.links)} ссылок ({axes}) — ссылки стали висячими",
            file=sys.stderr,
        )


async def run_sync(args: argparse.Namespace, product: Product, config: Config) -> int:
    """Один прогон синхронизации."""
    return await _sync_once(args, product, config)


async def run_watch(args: argparse.Namespace, product: Product, config: Config) -> int:
    """Периодическая синхронизация: N прогонов (0 — бесконечно)."""
    iteration = 0
    while True:
        code = await _sync_once(args, product, config)
        if code != 0:
            return code
        iteration += 1
        if args.iterations and iteration >= args.iterations:
            return 0
        await asyncio.sleep(args.interval)
