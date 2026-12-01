"""Модуль CLI: переименование объекта и всех ссылок (ADR-0036)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from axislar_core.contracts import (
    AxisDefinition,
    AxisKind,
    CategoricalValue,
    EntityId,
)

from nu.psi.contracts.beta import apply_rename, plan_rename, read_notes_with_text
from nu.psi.product import Product


def _read_map(path: str) -> list[tuple[str, str]]:
    """Прочитать пары `id<TAB>новое имя` из файла (пустые строки и # — пропуск)."""
    entries: list[tuple[str, str]] = []
    for number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        parts = text.split("\t") if "\t" in text else text.split("=", 1)
        if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():
            raise SystemExit(f"error: {path}:{number}: ожидается id<TAB>имя")
        entries.append((parts[0].strip(), parts[1].strip()))
    return entries


async def run_rename_batch(args: argparse.Namespace, product: Product) -> int:
    """Переименовать пачкой по файлу-карте: одна проверка, затем применение."""
    entries = _read_map(args.map)
    if not entries:
        print("error: карта переименований пуста", file=sys.stderr)
        return 2
    data_dir = Path(product.base) if args.data is None else Path(args.data)
    notes = read_notes_with_text(data_dir)
    plans = []
    missing: list[str] = []
    for entity_id, new_name in entries:
        entity = await product.core.storage.get(EntityId(entity_id))
        if entity is None:
            missing.append(entity_id)
            continue
        plan = plan_rename(entity, new_name, notes)
        plans.append(plan)
        for path in plan.ambiguous:
            print(f"warning: {new_name!r}: имя уже встречается в {path}", file=sys.stderr)
    print(f"переименований: {len(plans)}, не найдено: {len(missing)}")
    for entity_id in missing:
        print(f"warning: объект {entity_id} не найден", file=sys.stderr)
    if not args.apply:
        print("dry run: файлы не изменены (нужен --apply)")
        return 0 if plans else 2
    changed = 0
    for plan in plans:
        apply_rename(plan, data_dir)
        entity = await product.core.storage.get(EntityId(plan.entity_id))
        if entity is None:
            continue
        schema = await product.core.schema()
        if schema.axis("aliases") is None and plan.aliases:
            await product.core.add_axis(
                AxisDefinition(name="aliases", kind=AxisKind.CATEGORICAL, multi=True)
            )
        errors = await product.core.storage.upsert(
            entity.model_copy(
                update={
                    "facets": {
                        **entity.facets,
                        **plan_note_facets(entity, plan.new_name),
                        "aliases": tuple(CategoricalValue(value=alias) for alias in plan.aliases),
                    }
                }
            ),
            expected_rev=entity.rev,
        )
        if errors:
            for error in errors:
                print(f"error: {error.detail}", file=sys.stderr)
            return 2
        changed += 1
    print(f"переименовано объектов: {changed}")
    return 0


async def run_rename(args: argparse.Namespace, product: Product) -> int:
    """Показать план переименования и, по `--apply`, выполнить его."""
    if getattr(args, "map", None):
        return await run_rename_batch(args, product)
    if not args.id or not args.name:
        print("error: нужен --id и --name (или --map для пачки)", file=sys.stderr)
        return 2
    entity = await product.core.storage.get(args.id)
    if entity is None:
        print(f"error: объект {args.id} не найден", file=sys.stderr)
        return 2
    data_dir = Path(product.base) if args.data is None else Path(args.data)
    notes = read_notes_with_text(data_dir)
    plan = plan_rename(entity, args.name, notes)
    print(plan.summary())
    for path in plan.ambiguous:
        print(f"warning: имя уже встречается в {path}", file=sys.stderr)
    if not args.apply:
        print("dry run: файлы не изменены (нужен --apply)")
        return 0
    written = apply_rename(plan, data_dir)
    schema = await product.core.schema()
    if schema.axis("aliases") is None and plan.aliases:
        # Алиасы живут осью: добавляем её на лету, оси только добавляются.
        await product.core.add_axis(
            AxisDefinition(name="aliases", kind=AxisKind.CATEGORICAL, multi=True)
        )
    errors = await product.core.storage.upsert(
        entity.model_copy(
            update={
                "facets": {
                    **entity.facets,
                    **plan_note_facets(entity, args.name),
                    "aliases": tuple(CategoricalValue(value=alias) for alias in plan.aliases),
                }
            }
        ),
        expected_rev=entity.rev,
    )
    if errors:
        for error in errors:
            print(f"error: {error.detail}", file=sys.stderr)
        return 2
    print(f"переименовано: {args.id} → {args.name}; файлов изменено: {len(written)}")
    return 0


def plan_note_facets(entity: object, new_name: str) -> dict[str, tuple[object, ...]]:
    """Оси имени для записи в модель (name, иначе title)."""
    from axislar_core.contracts import TextValue

    facets = getattr(entity, "facets", {})
    axis = "name" if "name" in facets else "title" if "title" in facets else "name"
    return {axis: (TextValue(value=new_name),)}
