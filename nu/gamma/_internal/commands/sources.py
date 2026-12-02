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
