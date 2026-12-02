"""CLI реестра источников: add/list/show/remove (ADR-0046)."""

from __future__ import annotations

import argparse
import json
import sys

from nu.psi.contracts.beta import SourceRecord, SourceRegistry


def _dump(record: SourceRecord) -> dict[str, object]:
    return {
        "id": record.id,
        "path": str(record.path),
        "name": record.name,
        "profile": record.profile,
        "template": record.template,
        "last_scan": record.last_scan,
        "last_opened": record.last_opened,
        "exists": record.exists,
        "cache_dir": str(record.cache_dir),
    }


async def run_source_scan(args: argparse.Namespace) -> int:
    """Просканировать источник в его кэш (ADR-0046 §3).

    Схема берётся из шаблона, записанного у источника; модель пишется в
    `cache/sources/<id>/vault.sqlite3`, папка источника только читается.
    """
    from nu.gamma._internal.commands.sync import _sync_once
    from nu.psi.contracts.alpha import Config
    from nu.psi.contracts.iota import load_template
    from nu.psi.product import build_product

    registry = SourceRegistry()
    record = registry.get(args.id)
    if record is None:
        print(f"not found: {args.id}", file=sys.stderr)
        return 1
    if not record.exists:
        print(f"error: папка источника недоступна: {record.path}", file=sys.stderr)
        return 2
    if not record.template:
        print(
            "error: у источника нет шаблона осей — "
            f"agoralar source add {record.path} --template obsidian-vault",
            file=sys.stderr,
        )
        return 2

    template = load_template(record.template)
    cache = record.cache_dir
    cache.mkdir(parents=True, exist_ok=True)
    database = cache / "vault.sqlite3"
    config = Config(
        store="sqlite",
        data=database,
        plugins={name: dict(section) for name, section in template.plugins.items()},
        profile=template.profile,
    )
    product = build_product("sqlite", {"path": str(database)}, config=config)
    for axis in template.axes:
        await product.core.add_axis(axis)
    for scalar in template.scalars:
        await product.core.add_scalar(scalar)

    profile = template.profile
    if profile is None:  # pragma: no cover - шаблоны без профиля не сканируются
        print(f"error: шаблон {template.name!r} без профиля источника", file=sys.stderr)
        return 2
    sync_args = argparse.Namespace(
        source=profile.source,
        root=record.path,
        source_id=record.id,
        apply=True,
        incomplete=False,
        option=[],
        levels=None,
        code=[],
        state_file=cache / "sync.json",
    )
    code = await _sync_once(sync_args, product, config)
    if code != 0:
        return code
    registry.mark_scan(record.id)
    print(f"scan: {record.id} -> {cache}")
    return 0


def run_source(args: argparse.Namespace) -> int:
    """Операции реестра источников: без store, схемы и профиля в памяти."""
    registry = SourceRegistry()
    try:
        if args.command == "source-add":
            record = registry.add(args.path, name=args.name, template=args.template)
            state = "" if record.exists else " (папка недоступна)"
            print(f"{record.id} {record.path}{state}")
            return 0
        if args.command == "source-list":
            records = registry.list()
            if args.json:
                print(json.dumps([_dump(item) for item in records], ensure_ascii=False, indent=2))
            else:
                for item in records:
                    state = "" if item.exists else " (недоступен)"
                    print(f"{item.id} {item.name} {item.path}{state}")
            return 0
        if args.command == "source-show":
            found = registry.get(args.id)
            if found is None:
                print(f"not found: {args.id}", file=sys.stderr)
                return 1
            print(json.dumps(_dump(found), ensure_ascii=False, indent=2))
            return 0
        if args.command == "source-remove":
            record = registry.remove(args.id, delete_cache=args.delete_cache)
            suffix = " (кэш удалён)" if args.delete_cache else " (кэш сохранён)"
            print(f"removed {record.id}{suffix}")
            return 0
        raise ValueError(f"unknown source command: {args.command}")  # pragma: no cover
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


__all__ = ["run_source"]
