"""Модуль CLI: отчёт о структуре дерева перед разметкой (ADR-0041)."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path

from nu.iota.public.config import find_config, load_config, save_config
from nu.iota.public.walk import iter_files
from nu.psi.contracts.alpha import DepthLevel, ZoneProfile
from nu.psi.contracts.beta import analyze_tree, with_zone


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


def run_tree_apply(args: argparse.Namespace) -> int:
    """Назначить оси поддереву: зона пишется в профиль проекта (ADR-0043)."""
    path = Path(args.config) if args.config else find_config()
    if path is None:
        print("error: agoralar.toml не найден; укажите --config", file=sys.stderr)
        return 2
    config = load_config(path)
    profile = config.profile
    if profile is None:
        print(
            "error: в конфиге нет [source_profile]; сначала сделайте профиль через init",
            file=sys.stderr,
        )
        return 2
    depth = tuple(
        DepthLevel(axis=item.strip()) for item in (args.depth or "").split(",") if item.strip()
    )
    zone = ZoneProfile(
        matches=(args.match,),
        depth=depth,
        kind=args.kind,
        strip_codes=False if args.keep_codes else None,
    )
    try:
        updated = with_zone(profile, zone)
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    axes = ", ".join(level.axis for level in depth) or "—"
    kinds = f", kind={args.kind}" if args.kind else ""
    if args.dry_run:
        print(f"dry run: зона {args.match!r} → оси {axes}{kinds} (конфиг не изменён)")
        return 0
    save_config(replace(config, profile=updated), path)
    print(f"зона {args.match!r} добавлена в {path}: оси {axes}{kinds}")
    return 0
