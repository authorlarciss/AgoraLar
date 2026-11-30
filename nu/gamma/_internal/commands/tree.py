"""Модуль CLI: отчёт о структуре дерева перед разметкой (ADR-0041)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from nu.iota.public.walk import iter_files
from nu.psi.contracts.beta import analyze_tree


def run_tree_analyze(args: argparse.Namespace) -> int:
    """Показать, что видно в дереве. Разметку человек делает сам."""
    root = Path(args.root)
    if not root.is_dir():
        print(f"error: {root} не каталог", file=sys.stderr)
        return 2
    suffixes = [item for item in (args.suffixes or "").split(",") if item] or None
    report = analyze_tree(list(iter_files(root, suffixes=suffixes)))
    if args.json:
        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
        return 0
    print(f"источник: {root}")
    print(report.summary())
    return 0
