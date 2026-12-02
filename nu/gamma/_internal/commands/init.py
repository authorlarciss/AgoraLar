"""Модуль CLI: инициализация."""

from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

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
    """Создать проект из шаблона (ADR-0046 §7) или конфиг в папке (`--local`).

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
    if not getattr(args, "local", False):
        from nu.beta.public.projects import ProjectRegistry
        from nu.beta.public.settings import load_settings

        registry = ProjectRegistry()
        label = args.name or Path.cwd().name or template.name
        record = registry.create_project(
            label,
            profile=template.profile,
            plugins=dict(template.plugins),
            template=template.name,
        )
        settings = load_settings(record.data_dir)
        product = build_product(
            "sqlite",
            {"path": str(record.vault_path)},
            config=settings.as_config(store="sqlite", data=record.vault_path),
        )
        added, skipped, problems = await _apply_schema(product, template)
        print(f"project {record.id} {record.name}")
        print(f"data {record.data_dir}")
        print(f"template {template.name}: added {len(added)}, skipped {len(skipped)}")
        if skipped:
            print("  уже было (оси неизменяемы): " + ", ".join(skipped))
        if problems:
            print_errors(problems)
            return 2
        print(f"открыть: agoralar serve --project {record.id}")
        return 0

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
    added, skipped, problems = await _apply_schema(product, template)
    print(f"template {template.name}: added {len(added)}, skipped {len(skipped)}")
    if skipped:
        print("  уже было (оси неизменяемы): " + ", ".join(skipped))
    if problems:
        print_errors(problems)
        return 2
    return 0


async def _apply_schema(
    product: Any, template: Any
) -> tuple[list[str], list[str], list[DomainError]]:
    """Завести в сторе оси и скаляры шаблона; повторы — не ошибка."""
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
    return added, skipped, problems
