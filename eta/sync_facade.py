#!/usr/bin/env python3
"""Генерация фасадов модулей: `public/__init__.py` и `psi/contracts/<axis>.py`.

Правило импортов требует, чтобы всё публичное шло через `psi.contracts.*`.
Ручное дублирование этих списков уже приводило к ImportError и циклам,
поэтому списки выводятся из дерева `public/*.py`:

    python -m eta.sync_facade            # переписать
    python -m eta.sync_facade --check    # только проверить (exit 1 при расхождении)

Алиасы (`from ... import A as B`, где A != B) сохраняются как есть: это не
механика, а решение (например `GRAPH_LIMIT` для `DEFAULT_LIMIT`).
"""

from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path
from typing import Final

ROOT: Final = Path(__file__).resolve().parents[1]
NU: Final = ROOT / "nu"

HEADER_CONTRACTS = '"""Контракт {axis} продукта: публичные имена модуля."""\n'

HEADER_PUBLIC = '"""Публичный API модуля {axis}: реэкспорт из подмодулей."""\n'


def public_modules(axis_dir: Path) -> list[Path]:
    return sorted(path for path in axis_dir.glob("*.py") if path.name != "__init__.py")


def exported_names(module: Path) -> list[str]:
    """Имена верхнего уровня без подчёркивания: классы, функции, константы."""
    tree = ast.parse(module.read_text(encoding="utf-8"))
    names: list[str] = []
    for node in tree.body:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if not node.name.startswith("_"):
                names.append(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name) and not target.id.startswith("_"):
                    names.append(target.id)
    return names


def existing_aliases(path: Path) -> dict[str, tuple[str, str]]:
    """Алиасы из текущего файла: имя в фасаде → (модуль, исходное имя)."""
    if not path.is_file():
        return {}
    tree = ast.parse(path.read_text(encoding="utf-8"))
    aliases: dict[str, tuple[str, str]] = {}
    for node in tree.body:
        if not isinstance(node, ast.ImportFrom):
            continue
        for alias in node.names:
            if alias.asname and alias.asname != alias.name and node.module:
                aliases[alias.asname] = (node.module, alias.name)
    return aliases


def _sort_key(line: str) -> tuple[str, int, str, str]:
    """Порядок как у isort: модуль, затем CONSTANT → Class → function."""
    module, _, imported = line.partition(" import ")
    name = imported.split(" as ")[0].strip()
    if name.isupper():
        rank = 0
    elif name[:1].isupper():
        rank = 1
    else:
        rank = 2
    return module, rank, name, line


def _collect(axis: str) -> tuple[list[str], dict[str, tuple[str, str]]]:
    """Имена из подмодулей и алиасы публичного API (переносятся из HEAD)."""
    axis_dir = NU / axis / "public"
    if not public_modules(axis_dir):
        raise SystemExit(f"{axis}: нет подмодулей, фасад ведётся вручную")
    names: list[str] = []
    seen: dict[str, str] = {}
    collisions: set[str] = set()
    for module in public_modules(axis_dir):
        for name in exported_names(module):
            if name in seen and seen[name] != module.name:
                collisions.add(name)
                continue
            seen[name] = module.name
            names.append(name)
    names = [name for name in names if name not in collisions]
    aliases = existing_aliases(axis_dir / "__init__.py")
    return names, aliases


def build_public(axis: str) -> str:
    """`public/__init__.py`: реэкспорт подмодулей плюс сохранённые алиасы."""
    axis_dir = NU / axis / "public"
    names, aliases = _collect(axis)
    lines: list[str] = []
    exported: set[str] = set()
    for module in public_modules(axis_dir):
        for name in exported_names(module):
            if name not in names:
                continue
            lines.append(f"from nu.{axis}.public.{module.stem} import {name} as {name}")
            exported.add(name)
    for alias, (source_module, original) in sorted(aliases.items()):
        if alias in exported:
            continue
        lines.append(f"from {source_module} import {original} as {alias}")
        exported.add(alias)
    body = [HEADER_PUBLIC.format(axis=axis), "from __future__ import annotations", ""]
    body.extend(sorted(set(lines), key=_sort_key))
    body.extend(["", "__all__ = ["])
    body.extend(f'    "{name}",' for name in sorted(exported))
    body.append("]")
    body.append("")
    return "\n".join(body)


def build_contract(axis: str) -> str:
    """`psi/contracts/<axis>.py`: контракт = ровно публичный API модуля."""
    public_api = build_public(axis)
    names = [
        line.split('"')[1]
        for line in public_api.splitlines()
        if line.startswith('    "') and line.endswith('",')
    ]
    lines = [HEADER_CONTRACTS.format(axis=axis), "from __future__ import annotations", ""]
    ordered = sorted(
        names, key=lambda item: (0 if item.isupper() else 1 if item[:1].isupper() else 2, item)
    )
    lines.extend(f"from nu.{axis}.public import {name} as {name}" for name in ordered)
    lines.extend(["", "__all__ = ["])
    lines.extend(f'    "{name}",' for name in names)
    lines.append("]")
    lines.append("")
    return "\n".join(lines)


def axes() -> list[str]:
    return sorted(
        path.name
        for path in NU.iterdir()
        if path.is_dir() and (path / "public").is_dir() and path.name not in {"psi"}
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="синхронизация фасадов public/psi.contracts")
    parser.add_argument("--check", action="store_true", help="только проверить")
    parser.add_argument("--axis", action="append", default=[], help="только эти модули")
    args = parser.parse_args(argv)

    targets = args.axis or axes()
    drift: list[str] = []
    for axis in targets:
        for target, builder in (("public", build_public), ("contract", build_contract)):
            try:
                text = builder(axis)
            except SystemExit as error:
                if "вручную" in str(error):
                    continue
                raise
            path = (
                NU / "psi" / "contracts" / f"{axis}.py"
                if target == "contract"
                else NU / axis / "public" / "__init__.py"
            )
            current = path.read_text(encoding="utf-8") if path.is_file() else ""
            if current == text:
                continue
            if args.check:
                drift.append(str(path.relative_to(ROOT)))
                continue
            path.write_text(text, encoding="utf-8")
            print(f"обновлено: {path.relative_to(ROOT)}")

    if args.check and drift:
        print("расхождение фасадов:", file=sys.stderr)
        for item in drift:
            print(f"  - {item}", file=sys.stderr)
        return 1
    if not args.check:
        print(f"facade: проверено модулей {len(targets)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
