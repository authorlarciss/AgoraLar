"""Обход дерева источника для отчётов (ADR-0041).

Только чтение и только пути: содержимое файлов разбирают плагины. Здесь
нужен список относительных путей, чтобы анализатор структуры и экспорт
говорили об одном и том же дереве.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from pathlib import Path

#: Служебные каталоги, которые не считаются структурой.
SKIP_DIRS = frozenset({".git", ".obsidian", ".trash", "node_modules", "__pycache__"})


def iter_files(
    root: Path,
    *,
    suffixes: Iterable[str] | None = None,
    skip_dirs: Iterable[str] = SKIP_DIRS,
) -> Iterator[str]:
    """Относительные posix-пути файлов под `root` в стабильном порядке."""
    allowed = {suffix.lower() for suffix in suffixes} if suffixes else None
    skipped = set(skip_dirs)
    base = Path(root)
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        if skipped & set(path.relative_to(base).parts[:-1]):
            continue
        if allowed is not None and path.suffix.lower() not in allowed:
            continue
        yield path.relative_to(base).as_posix()
