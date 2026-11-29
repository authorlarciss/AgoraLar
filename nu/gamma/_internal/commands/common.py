"""Модуль CLI: общие разбор и сборка."""

from __future__ import annotations

import argparse
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path

from axislar_core.contracts import (
    ArtifactRef,
    AxisKind,
    CategoricalValue,
    DomainError,
    Entity,
    EntityId,
    FacetValue,
    MeasurableValue,
    Query,
    ReferenceValue,
    StorageSchema,
)

from nu.psi.contracts.alpha import Config
from nu.psi.contracts.beta import (
    Journal,
    journal_path_for,
)
from nu.psi.contracts.iota import (
    load_config,
    parse_filter,
)
from nu.psi.product import Product


class CliError(ValueError):
    """Ошибка ввода пользователя: печатается без трейсбека."""


def print_errors(errors: Sequence[DomainError]) -> None:
    for error in errors:
        print(str(error), file=sys.stderr)


def parse_scalar(token: str) -> tuple[str, str]:
    """`title=Alpha` → (name, value)."""
    name, separator, value = token.partition("=")
    if not separator or not name:
        raise CliError(f"bad scalar {token!r}, expected name=value")
    return name, value


def parse_facet(schema: StorageSchema, token: str) -> tuple[str, tuple[FacetValue, ...]]:
    """`theme=cyberpunk,noir` → фасет с типом из схемы."""
    name, separator, raw = token.partition("=")
    if not separator or not name:
        raise CliError(f"bad facet {token!r}, expected axis=value[,value]")

    axis = schema.axis(name)
    if axis is None:
        known = ", ".join(item.name for item in schema.axes) or "<нет осей>"
        raise CliError(f"unknown axis {name!r}; declared: {known}")

    raw_values = [piece for piece in raw.split(",") if piece]
    if not raw_values:
        raise CliError(f"facet {token!r} requires at least one value")

    values: list[FacetValue] = []
    for piece in raw_values:
        if axis.kind is AxisKind.MEASURABLE:
            try:
                values.append(MeasurableValue(value=float(piece)))
            except ValueError as error:
                raise CliError(f"axis {name!r} is measurable, got {piece!r}") from error
        elif axis.kind is AxisKind.REFERENCE:
            values.append(ReferenceValue(target=EntityId(piece)))
        else:
            values.append(CategoricalValue(value=piece))
    return name, tuple(values)


async def build_entity(schema: StorageSchema, args: argparse.Namespace, product: Product) -> Entity:
    facets: dict[str, tuple[FacetValue, ...]] = {}
    for token in args.facet:
        name, values = parse_facet(schema, token)
        if name in facets:
            raise CliError(f"facet {name!r} is given twice")
        facets[name] = values
    scalars = dict(parse_scalar(token) for token in args.scalar)
    artifacts = await build_artifact_refs(product, args.artifact)
    return Entity(
        id=EntityId(args.id),
        kind=args.kind,
        scalars=scalars,
        facets=facets,
        artifacts=artifacts,
    )


async def build_artifact_refs(product: Product, tokens: Sequence[str]) -> dict[str, ArtifactRef]:
    """`--artifact role=hash` → ссылки; метаданные берутся из хранилища.

    Продукт не выдумывает `media_type` и `size`: он спрашивает хранилище,
    поэтому ссылка всегда согласована с байтами.
    """
    references: dict[str, ArtifactRef] = {}
    for token in tokens:
        role, separator, content_hash = token.partition("=")
        if not separator or not role or not content_hash:
            raise CliError(f"bad --artifact {token!r}, expected role=hash")
        if role in references:
            raise CliError(f"artifact role {role!r} is given twice")
        stored = await product.core.get_artifact(content_hash)
        if stored is None:
            raise CliError(f"unknown artifact {content_hash!r}")
        references[role] = ArtifactRef(
            content_hash=stored.content_hash, media_type=stored.media_type, size=stored.size
        )
    return references


def build_query(args: argparse.Namespace) -> Query:
    return Query(
        all=tuple(parse_filter(token) for token in args.filter),
        limit=args.limit,
        offset=args.offset,
    )


def parse_options(tokens: Sequence[str]) -> dict[str, object]:
    """`--option key=value` → словарь параметров плагина.

    Значение разбирается как TOML-скаляр: `true`, `42`, `3.5`, `["a","b"]`
    и `"строка"` работают как в конфиге. Что не является TOML — остаётся
    строкой (`query=SELECT * FROM t` не требует кавычек).
    """
    options: dict[str, object] = {}
    for token in tokens:
        key, separator, raw = token.partition("=")
        if not separator or not key:
            raise CliError(f"bad --option {token!r}, expected key=value")
        options[key] = parse_option_value(raw)
    return options


def parse_option_value(raw: str) -> object:
    """Разобрать значение `--option` как TOML-скаляр, иначе — строка."""
    try:
        parsed = tomllib.loads(f"value = {raw}")
    except tomllib.TOMLDecodeError:
        return raw
    return parsed.get("value", raw)


def source_root_from_config(config: Config) -> Path | None:
    """Корень файлов источника: первая секция плагина с параметром `root`."""
    for name in sorted(config.plugins):
        root = config.plugins[name].get("root")
        if isinstance(root, str) and root:
            return Path(root)
    return None


def resolve_config(args: argparse.Namespace) -> Config:
    """Прочитать конфиг: явный `--config` или поиск вверх от cwd."""
    return load_config(args.config)


def journal_for(config: Config) -> Journal:
    """Журнал правок рядом с данными хранилища."""
    base = config.data.parent if config.data is not None else Path.cwd()
    return Journal(journal_path_for(base))


def _split_values(raw: str) -> list[str]:
    values = [piece.strip() for piece in raw.split(",") if piece.strip()]
    if not values:
        raise CliError("операция требует хотя бы одно значение")
    return values
