"""CLI реестра проектов: add/list/show/remove/relink (ADR-0029)."""

from __future__ import annotations

import argparse
import json
import sys

from nu.psi.contracts.beta import (
    ProjectRecord,
    ProjectRegistry,
    SourceRegistry,
    import_source,
    stored_counts,
)


def _dump(record: ProjectRecord) -> dict[str, object]:
    return {
        "id": record.id,
        "path": str(record.path),
        "name": record.name,
        "last_opened": record.last_opened,
        "kind": record.kind,
        "imported_from": record.imported_from,
        "source_id": record.source_id,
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


async def run_project_import(args: argparse.Namespace) -> int:
    """Импорт источника в новый внутренний проект (ADR-0046 §4).

    Два шага и предупреждение: источник становится легаси, автосинка у
    проекта нет, истина — данные проекта. Без `--yes` в неинтерактивном
    запуске импорт не выполняется.
    """
    from nu.gamma._internal.commands.sources import run_source_scan

    sources = SourceRegistry()
    source = sources.get(args.source_id)
    if source is None:
        print(f"not found: {args.source_id}", file=sys.stderr)
        return 1
    if not source.exists:
        print(f"error: папка источника недоступна: {source.path}", file=sys.stderr)
        return 2

    if source.last_scan is None:
        print(f"scan: {source.id} (ещё не сканировался)")
        code = await run_source_scan(argparse.Namespace(id=source.id))
        if code != 0:
            return code
        source = sources.get(source.id)
        assert source is not None

    counts = stored_counts(source.cache_dir / "vault.sqlite3")
    total = sum(counts.values())
    kinds = ", ".join(f"{kind}={count}" for kind, count in sorted(counts.items())) or "пусто"
    print(f"source: {source.id} ({source.path})")
    print(f"objects: {total} ({kinds})")
    print(f"template: {source.template or '—'}")
    print(
        "warning: после импорта папка-источник становится легаси: "
        "автоматической синхронизации не будет, данные проекта — единственная истина",
        file=sys.stderr,
    )

    if not args.yes:
        if not sys.stdin.isatty():
            print("error: нужен --yes (импорт без подтверждения)", file=sys.stderr)
            return 2
        answer = input("импортировать в новый проект? [y/N] ").strip().lower()
        if answer not in {"y", "yes", "д", "да"}:
            print("отменено")
            return 1

    try:
        record = import_source(ProjectRegistry(), source, name=args.name)
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(f"project {record.id} {record.name}")
    print(f"data: {record.data_dir}")
    print(f"imported_from: {record.imported_from}")
    print("синхронизация проекта: выключена (опция — agoralar project sync)")
    return 0


__all__ = ["run_project", "run_project_import"]
