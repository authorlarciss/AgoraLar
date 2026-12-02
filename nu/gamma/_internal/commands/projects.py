"""CLI реестра проектов: add/list/show/remove/relink (ADR-0029)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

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
                    where = str(item.path) if item.path is not None else str(item.data_dir)
                    print(f"{item.id} {item.name} {where}{state}")
            return 0
        if args.command == "project-show":
            found = registry.get(args.id)
            if found is None:
                print(f"not found: {args.id}", file=sys.stderr)
                return 1
            print(json.dumps(_dump(found), ensure_ascii=False, indent=2))
            return 0
        if args.command == "project-rename":
            record, warning = registry.rename(args.id, args.name)
            if warning:
                print(f"warning: {warning}", file=sys.stderr)
            print(f"renamed {record.id} -> {record.name}")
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


async def run_project_sync(args: argparse.Namespace) -> int:
    """Синхронизация импортированного проекта с его источником (опция).

    По умолчанию — план; запись только по `--apply`. Правки в модели после
    импорта могут быть затёрты: предупреждаем всегда (ADR-0046 §5).
    """
    from nu.beta.public.settings import load_settings
    from nu.gamma._internal.commands.sync import _sync_once
    from nu.psi.product import build_product

    registry = ProjectRegistry()
    record = registry.get(args.id)
    if record is None:
        print(f"not found: {args.id}", file=sys.stderr)
        return 1
    if record.kind != "internal":
        print(
            "error: синхронизация доступна только импортированному проекту; "
            "для внешней папки работает agoralar source scan",
            file=sys.stderr,
        )
        return 2
    if not record.imported_from:
        print("error: у проекта нет источника (imported_from)", file=sys.stderr)
        return 2
    root = Path(record.imported_from)
    if not root.is_dir():
        print(f"error: папка источника недоступна: {root}", file=sys.stderr)
        return 2
    settings = load_settings(record.data_dir)
    profile = settings.profile
    if profile is None:
        print(
            "error: у проекта нет профиля источника — синхронизировать нечем",
            file=sys.stderr,
        )
        return 2

    config = settings.as_config(store="sqlite", data=record.vault_path)
    product = build_product("sqlite", {"path": str(record.vault_path)}, config=config)
    if settings.template:
        # Проекты, созданные до появления поля template, и кэши, заведённые без
        # скаляров, лечим здесь: схема догоняется из шаблона, повтор — не ошибка.
        from nu.psi.contracts.iota import load_template

        template = load_template(settings.template)
        for axis in template.axes:
            await product.core.add_axis(axis)
        for scalar in template.scalars:
            await product.core.add_scalar(scalar)
    print(f"project: {record.id} ({record.name})")
    print(f"source: {root}")
    print(
        "warning: синхронизация перезапишет модель проекта данными источника; "
        "правки, сделанные после импорта, могут быть потеряны",
        file=sys.stderr,
    )
    sync_args = argparse.Namespace(
        source=profile.source,
        root=root,
        source_id=record.source_id or record.id,
        apply=args.apply,
        incomplete=False,
        option=[],
        levels=None,
        code=[],
        state_file=record.data_dir / "sync.json",
    )
    from axislar_core.beta.public.sync import SyncError

    try:
        return await _sync_once(sync_args, product, config)
    except SyncError as error:
        print(f"error: {error}", file=sys.stderr)
        print(
            "error: схема проекта не совпадает с тем, что пишет источник. "
            "Скорее всего профиль источника создан без текстовых осей "
            "(text_axes), и источник пишет скаляры path/filename. "
            "Варианты: 1) пересоздать проект — agoralar project import "
            f"{record.source_id or '<source>'} --yes; 2) объявить недостающее: "
            "agoralar schema add-scalar --name <имя>",
            file=sys.stderr,
        )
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
