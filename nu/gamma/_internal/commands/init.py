"""Модуль CLI: инициализация."""

from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from pathlib import Path

from axislar_core.contracts import (
    DomainError,
    ErrorCode,
)

from nu.gamma._internal.commands.common import (
    print_errors,
)
from nu.psi.contracts.alpha import Config
from nu.psi.contracts.iota import (
    DEFAULT_CONFIG_NAME,
    available_templates,
    load_config,
    load_template,
    save_config,
)
from nu.psi.product import build_product


async def run_init(args: argparse.Namespace) -> int:
    """Создать конфиг и схему из шаблона (ROADMAP §1).

    Шаблон не создаёт объектов: только `agoralar.toml` и оси/скаляры в
    хранилище. Оси неизменяемы (DOMAIN A4), поэтому повторный запуск умеет
    только добавлять недостающие — существующие пропускаются с сообщением.
    """
    if args.list_templates:
        for template in available_templates():
            profile = f", профиль {template.profile.name}" if template.profile else ""
            print(f"{template.describe()}{profile}")
        return 0
    if not args.template:
        print("error: нужен --template (список: agoralar init --list)", file=sys.stderr)
        return 2

    template = load_template(args.template)
    target = args.config or Path.cwd() / DEFAULT_CONFIG_NAME
    if target.exists() and not args.force:
        print(
            f"error: {target} уже существует; --force добавит недостающие оси",
            file=sys.stderr,
        )
        return 2
    if not target.exists():
        save_config(
            Config(store=template.store, plugins=dict(template.plugins), profile=template.profile),
            target,
        )
        print(f"config {target} created from template {template.name}")
        if template.profile is not None:
            print(f"profile {template.profile.name} ({template.profile.source}) is set")

    config = load_config(target)
    if template.profile is not None and config.profile is None:
        save_config(replace(config, profile=template.profile), target)
        config = load_config(target)
        print(f"profile {template.profile.name} ({template.profile.source}) added to {target}")
    product = build_product(config=config)
    added: list[str] = []
    skipped: list[str] = []
    problems: list[DomainError] = []

    for axis in template.axes:
        errors = await product.core.add_axis(axis)
        if not errors:
            added.append(f"axis {axis.name}")
        elif all(error.code is ErrorCode.DUPLICATE_AXIS for error in errors):
            skipped.append(f"axis {axis.name}")
        else:
            problems.extend(errors)

    for scalar in template.scalars:
        errors = await product.core.add_scalar(scalar)
        if not errors:
            added.append(f"scalar {scalar.name}")
        elif all(error.code is ErrorCode.DUPLICATE_SCALAR for error in errors):
            skipped.append(f"scalar {scalar.name}")
        else:
            problems.extend(errors)

    print(f"template {template.name}: added {len(added)}, skipped {len(skipped)}")
    if skipped:
        print("  уже было (оси неизменяемы): " + ", ".join(skipped))
    if problems:
        print_errors(problems)
        return 2
    return 0
