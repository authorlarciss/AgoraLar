"""CLI реестра проектов: add/list/show/remove/relink (ADR-0029)."""

from __future__ import annotations

import argparse
import json
import sys

from nu.psi.contracts.beta import ProjectRecord, ProjectRegistry


def _dump(record: ProjectRecord) -> dict[str, object]:
    return {
        "id": record.id,
        "path": str(record.path),
        "name": record.name,
        "last_opened": record.last_opened,
        "exists": record.exists,
        "data_dir": str(record.data_dir),
    }


def run_project(args: argparse.Namespace) -> int:
    """Операции реестра; сюда не нужен ни store, ни схема."""
    registry = ProjectRegistry()
    try:
        if args.command == "project-add":
            record = registry.add(args.path, name=args.name)
            print(f"{record.id} {record.path}")
            return 0
        if args.command == "project-list":
            records = registry.list()
            if args.json:
                print(json.dumps([_dump(item) for item in records], ensure_ascii=False, indent=2))
            else:
                for item in records:
                    state = "" if item.exists else " (недоступен: relink)"
                    print(f"{item.id} {item.name} {item.path}{state}")
            return 0
        if args.command == "project-show":
            found = registry.get(args.id)
            if found is None:
                print(f"not found: {args.id}", file=sys.stderr)
                return 1
            print(json.dumps(_dump(found), ensure_ascii=False, indent=2))
            return 0
        if args.command == "project-remove":
            record = registry.remove(args.id, delete_data=args.delete_data)
            suffix = " (данные удалены)" if args.delete_data else " (данные сохранены)"
            print(f"removed {record.id}{suffix}")
            return 0
        record = registry.relink(args.id, args.path)
        print(f"relinked {record.id} -> {record.path}")
        return 0
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


__all__ = ["run_project"]
