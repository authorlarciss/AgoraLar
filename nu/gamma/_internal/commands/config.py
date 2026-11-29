"""Модуль CLI: конфиг и рендер."""

from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path

from axislar_core.contracts import (
    QueryResult,
    StorageSchema,
)

from nu.psi.contracts.alpha import BUILTIN_STORE, Config
from nu.psi.contracts.beta import (
    PluginRegistry,
)
from nu.psi.contracts.iota import (
    DEFAULT_CONFIG_NAME,
    find_config,
    save_config,
)
from nu.psi.contracts.mu import KERNEL_CONTRACT_VERSION
from nu.psi.product import Product


def use_store(args: argparse.Namespace, config: Config) -> int:
    """Записать выбранное хранилище в конфиг, проверив его в реестре."""
    name: str = args.name
    if name != BUILTIN_STORE:
        registry = PluginRegistry(core_contract=KERNEL_CONTRACT_VERSION)
        registry.get(name)

    target = args.config or find_config() or Path.cwd() / DEFAULT_CONFIG_NAME
    updated = replace(config, store=name, data=args.store_data or config.data)
    save_config(updated, target)
    print(f"store {name} -> {target}")
    return 0


def render_config_state(config: Config, path: Path | None) -> str:
    """Человекочитаемое состояние конфига."""
    source = str(path or find_config() or "<нет файла: значения по умолчанию>")
    lines = [f"config: {source}", f"store: {config.store}"]
    if config.data is not None:
        lines.append(f"data: {config.data}")
    for name, section in sorted(config.plugins.items()):
        pairs = ", ".join(f"{key}={value}" for key, value in sorted(section.items()))
        lines.append(f"plugins.{name}: {pairs or '<пусто>'}")
    return "\n".join(lines)


def render_schema(schema: StorageSchema, as_json: bool) -> str:
    if as_json:
        return schema.model_dump_json(indent=2)
    if not schema.axes and not schema.scalars:
        return "<пустая схема>"
    lines = [
        f"axis {axis.name}: {axis.kind.value}"
        f"{' multi' if axis.multi else ''}"
        f"{f' target={axis.target}' if axis.target else ''}"
        f"{f' strict={list(axis.values)}' if axis.strict else ''}"
        for axis in schema.axes
    ]
    lines += [
        f"scalar {scalar.name}{' searchable' if scalar.searchable else ''}"
        for scalar in schema.scalars
    ]
    return "\n".join(lines)


def render_result(result: QueryResult, as_json: bool) -> str:
    if as_json:
        return result.model_dump_json(indent=2)
    ids = "\n".join(str(entity_id) for entity_id in result.ids)
    header = f"# total={result.total} limit={result.limit} offset={result.offset}"
    return f"{header}\n{ids}".rstrip()


def render_plugins(product: Product, as_json: bool) -> str:
    available = [manifest.describe() for manifest in product.registry.available]
    rejected = [item.describe() for item in product.registry.rejected]
    if as_json:
        return json.dumps(
            {
                "available": [
                    {
                        "name": manifest.name,
                        "kind": manifest.kind.value,
                        "requires_contract": manifest.requires_contract,
                    }
                    for manifest in product.registry.available
                ],
                "rejected": [
                    {"name": item.name, "kind": item.kind, "reason": item.reason}
                    for item in product.registry.rejected
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
    lines = [f"available: {', '.join(available) or '<нет>'}"]
    lines += [f"rejected: {item}" for item in rejected]
    return "\n".join(lines)
