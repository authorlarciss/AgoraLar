"""CLI продукта: тонкий клиент над `Product`.

Здесь нет доменной логики: разбор аргументов, вызов контрактов ядра,
печать. Типизация значений по схеме — в ядре, выбор бэкенда — в реестре.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import sys
import tomllib
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import TextIO

from axislar_core.contracts import (
    ActionKind,
    ArtifactRef,
    AxisDefinition,
    AxisKind,
    CategoricalValue,
    DomainError,
    Entity,
    EntityId,
    ErrorCode,
    FacetValue,
    IReferenceIndex,
    IStorageEngine,
    MeasurableValue,
    Query,
    QueryResult,
    ReferenceValue,
    ScalarDefinition,
    StorageQueryError,
    StorageSchema,
    SyncPlan,
    SyncPolicy,
    apply_plan,
    collect_dangling,
    plan_sync,
)

from nu.gamma._internal.export import (
    ExportError,
    apply_export,
    plan_export,
    render_plan,
)
from nu.psi.contracts.alpha import BUILTIN_STORE, Config
from nu.psi.contracts.beta import (
    FacetPatch,
    Journal,
    JournalError,
    PluginRegistry,
    SyncState,
    UnknownPluginError,
    journal_path_for,
    journaled_patch,
    load_state,
    make_entry,
    record_sync,
    save_state,
    state_path_for,
    sync_now,
    undo_last,
)
from nu.psi.contracts.iota import (
    DEFAULT_CONFIG_NAME,
    ConfigError,
    ParseError,
    available_templates,
    find_config,
    load_config,
    load_template,
    parse_filter,
    save_config,
)
from nu.psi.contracts.mu import KERNEL_CONTRACT_VERSION
from nu.psi.product import Product, build_product

#: Размер куска при потоковой отдаче артефакта в CLI.
CLI_STREAM_CHUNK = 1 << 20


class CliError(ValueError):
    """Ошибка ввода пользователя: печатается без трейсбека."""


# ------------------------------------------------------------------ разбор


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


def _sync_options(args: argparse.Namespace, config: Config) -> dict[str, object]:
    """Настройки источника: секция конфига, аргументы CLI, затем `--option`.

    Плагин-источник сам знает свои параметры (файловое дерево, DSN, URL),
    поэтому продукт не перечисляет их: конфиг даёт базу, явные флаги её
    уточняют, `--option` перекрывает всё.
    """
    options: dict[str, object] = config.source_options_for(args.source)
    if args.root is not None:
        options["root"] = str(args.root)
    if args.source_id is not None:
        options["source_id"] = args.source_id
    if args.levels:
        options["levels"] = [part.strip() for part in args.levels.split(",") if part.strip()]
    if args.code:
        codes: dict[str, str] = {}
        for item in args.code:
            code, separator, section = item.partition("=")
            if not separator:
                raise CliError(f"bad --code {item!r}, expected CODE=section")
            codes[code] = section
        options["codes"] = codes
    options.update(parse_options(args.option))
    return options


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


def _state_file(args: argparse.Namespace) -> Path:
    return args.state_file or state_path_for(Path.cwd())


async def _sync_once(args: argparse.Namespace, product: Product, config: Config) -> int:
    """Один прогон: план, отчёт, применение и запись истории."""
    manifest = product.registry.get(args.source)
    options = _sync_options(args, config)
    source = manifest.factory(options)

    from axislar_core.contracts import IEntitySource

    if not isinstance(source, IEntitySource):
        raise CliError(f"plugin {args.source!r} is not an entity source")

    source_id = str(options.get("source_id", ""))
    scanned = [entity async for entity in source.scan()]
    storage = product.core.storage
    existing = await storage.list_entities(include_deleted=True)
    policy = SyncPolicy(source_id=source_id, complete=not args.incomplete)
    plan = plan_sync(scanned, existing, policy)

    state_path = _state_file(args)
    history = load_state(state_path)
    previous = history.get(source_id)

    counts = plan.kinds()
    summary = (
        ", ".join(f"{kind}={count}" for kind, count in sorted(counts.items())) or "нет изменений"
    )
    print(f"source: {source.describe()}")
    print(f"[{sync_now().isoformat(timespec='seconds')}] scanned: {len(scanned)}; plan: {summary}")
    if previous is not None:
        print(f"previous: {previous.describe()}")
    for conflict in plan.conflicts:
        print(f"conflict: {conflict.reason} ({conflict.key})", file=sys.stderr)
    for warning in getattr(source, "warnings", ()):
        print(f"warning: {warning}", file=sys.stderr)

    if not args.apply:
        print("dry run: use --apply to write changes")
        return 0

    applied = await apply_plan(storage, plan)
    await _warn_dangling(storage, plan)
    record = SyncState(
        source_id=source_id,
        last_run_at=sync_now(),
        scanned=len(scanned),
        counts=counts,
        conflicts=len(plan.conflicts),
    )
    save_state(state_path, record_sync(history, record))
    print(f"applied: {applied}; state: {state_path}")
    return 0


async def _warn_dangling(storage: IStorageEngine, plan: SyncPlan) -> None:
    """Предупредить, если tombstone из источника оставил висячие ссылки.

    Синхронизация политику удаления не проходит (ADR-0025 ядра): источник —
    владелец фактов, и запрет остановил бы её навсегда. Но молчать нельзя:
    висячая ссылка видна только в карточке и графе, то есть поздно.
    """
    tombstoned = tuple(
        action.entity.id for action in plan.actions if action.kind == ActionKind.TOMBSTONE
    )
    if not tombstoned:
        return
    dangling = await collect_dangling(storage, tombstoned)
    for item in dangling:
        axes = ", ".join(sorted({link.axis for link in item.links}))
        print(
            f"warning: {item.target} удалён, но на него ссылаются "
            f"{len(item.links)} ссылок ({axes}) — ссылки стали висячими",
            file=sys.stderr,
        )


async def run_sync(args: argparse.Namespace, product: Product, config: Config) -> int:
    """Один прогон синхронизации."""
    return await _sync_once(args, product, config)


async def run_watch(args: argparse.Namespace, product: Product, config: Config) -> int:
    """Периодическая синхронизация: N прогонов (0 — бесконечно)."""
    iteration = 0
    while True:
        code = await _sync_once(args, product, config)
        if code != 0:
            return code
        iteration += 1
        if args.iterations and iteration >= args.iterations:
            return 0
        await asyncio.sleep(args.interval)


async def run_extract(args: argparse.Namespace, product: Product, config: Config) -> int:
    """Извлечь факты из артефакта объекта экстрактором (6.1)."""
    from nu.psi.contracts.alpha import PluginKind
    from nu.psi.contracts.beta import extract_facts

    extractors = [
        manifest for manifest in product.registry.available if manifest.kind is PluginKind.EXTRACTOR
    ]
    if not extractors:
        raise CliError("нет установленных экстракторов (вид плагина extractor)")
    if args.extractor:
        manifest = product.registry.get(args.extractor)
        if manifest.kind is not PluginKind.EXTRACTOR:
            raise CliError(f"plugin {args.extractor!r} не экстрактор")
    else:
        manifest = extractors[0]

    extractor = manifest.factory(config.plugin_options_for(manifest.name))
    result = await extract_facts(
        product.core.storage,
        EntityId(args.id),
        extractor,
        plugin_name=manifest.name,
        role=args.role,
        write=args.apply,
    )
    if result.facts:
        print("факты: " + ", ".join(f"{name}={value}" for name, value in result.facts.items()))
    if result.applied:
        print("применено: " + ", ".join(result.applied))
    for name, reason in result.skipped:
        print(f"пропущено {name}: {reason}", file=sys.stderr)
    if result.errors:
        print_errors(list(result.errors))
        return 2
    if not args.apply:
        print("dry-run: ничего не записано (--apply, чтобы применить)")
    return 0


async def run_analyze(args: argparse.Namespace, product: Product, config: Config) -> int:
    """Производные артефакты: входная роль → роль, названная анализатором."""
    manifest = product.registry.get(args.analyzer)
    options: dict[str, object] = config.plugin_options_for(args.analyzer)
    options.update(parse_options(args.option))
    analyzer = manifest.factory(options)

    from nu.psi.contracts.beta import IAnalyzer

    if not isinstance(analyzer, IAnalyzer):
        raise CliError(f"plugin {args.analyzer!r} is not an analyzer")

    from nu.psi.contracts.beta import AnalyzeStatus, analyze_entity

    entities = await product.core.storage.list_entities()
    analyzed = skipped_type = up_to_date = 0
    for entity in entities:
        result = await analyze_entity(
            product.core.storage,
            entity.id,
            analyzer,
            plugin_name=args.analyzer,
            input_role=args.input_role,
            output_role=args.output_role,
            force=args.force,
            apply=args.apply,
            at=sync_now(),
        )
        if result.status is AnalyzeStatus.ANALYZED:
            analyzed += 1
        elif result.status is AnalyzeStatus.WRONG_TYPE:
            skipped_type += 1
        elif result.status is AnalyzeStatus.UP_TO_DATE:
            up_to_date += 1
        elif result.status is AnalyzeStatus.MISSING_ARTIFACT:
            print(
                f"warning: artifact is missing for {entity.id}",
                file=sys.stderr,
            )

    print(f"analyzer: {analyzer.describe()}")
    print(
        f"scanned: {len(entities)}; analyzed: {analyzed}; "
        f"skipped by media type: {skipped_type}; up to date: {up_to_date}"
    )
    if not args.apply:
        print("dry run: use --apply to write changes")
    else:
        print(f"applied: {analyzed}")
    return 0


async def put_artifact(args: argparse.Namespace, product: Product) -> int:
    """Положить файл в хранилище артефактов потоком (ADR-0027); печатает адрес."""
    if not args.media_type:
        raise CliError("invalid artifact: media_type is required")
    try:
        size = args.file.stat().st_size
        with args.file.open("rb") as stream:
            written = await product.core.put_artifact_stream(stream, args.media_type, size=size)
    except OSError as error:
        raise CliError(f"cannot read {args.file}: {error}") from error

    if written.errors or written.ref is None:
        print_errors(written.errors)
        return 2
    print(f"{written.ref.content_hash} {written.ref.size}B (deduplicated by content)")
    return 0


async def get_artifact(args: argparse.Namespace, product: Product) -> int:
    """Отдать байты артефакта: потоком в файл или base64 в stdout."""
    stream = await product.core.open_artifact(args.hash)
    if stream is None:
        print(f"not found: {args.hash}", file=sys.stderr)
        return 1

    if args.out is None:
        # base64 в stdout — формат ответа, а не способ хранения: здесь байты
        # всё равно проходят через память.
        with stream:
            print(base64.b64encode(stream.read()).decode("ascii"))
        return 0

    args.out.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    try:
        with stream, args.out.open("wb") as target:
            while chunk := stream.read(CLI_STREAM_CHUNK):
                total += len(chunk)
                target.write(chunk)
    except OSError as error:
        raise CliError(f"cannot write {args.out}: {error}") from error
    print(f"{args.out} ({total}B)")
    return 0


async def collect_artifacts(args: argparse.Namespace, product: Product) -> int:
    """Сборка мусора: удалить артефакты, на которые никто не ссылается."""
    from nu.psi.contracts.beta import apply_artifact_gc, plan_artifact_gc

    plan = await plan_artifact_gc(product.core.storage)
    print(f"недостижимых артефактов: {plan.total_to_delete}, освободится: {plan.freed_bytes}B")
    for content_hash in plan.unreachable[:20]:
        print(f"  {content_hash}")
    if not args.apply:
        print("dry-run: ничего не удалено (--apply, чтобы удалить)")
        return 0
    plan, removed = await apply_artifact_gc(product.core.storage)
    print(f"удалено: {len(removed)}")
    return 0


async def remove_artifact(args: argparse.Namespace, product: Product) -> int:
    """Удалить артефакт, на который никто не ссылается."""
    errors = await product.core.delete_artifact(args.hash)
    if errors:
        print_errors(errors)
        return 2
    print(f"deleted {args.hash}")
    return 0


# ------------------------------------------------------------------- печать


def print_errors(errors: Sequence[DomainError]) -> None:
    for error in errors:
        print(str(error), file=sys.stderr)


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


def render_artifacts(references: Sequence[ArtifactRef], as_json: bool) -> str:
    if as_json:
        return json.dumps(
            [
                {
                    "content_hash": reference.content_hash,
                    "media_type": reference.media_type,
                    "size": reference.size,
                }
                for reference in references
            ],
            ensure_ascii=False,
            indent=2,
        )
    if not references:
        return "<артефактов нет>"
    lines = [
        f"{reference.content_hash} {reference.media_type} {reference.size}B"
        for reference in references
    ]
    return "\n".join(lines)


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


# ------------------------------------------------------------------ команды


def serve_token(args: argparse.Namespace) -> str | None:
    """Токен HTTP: аргумент, иначе переменная окружения, иначе нет."""
    raw = args.token or os.environ.get("AGORALAR_TOKEN")
    return raw or None


def should_open_browser(args: argparse.Namespace, *, interactive: bool | None = None) -> bool:
    """Открывать ли браузер после старта сервера.

    По умолчанию — да, но только в интерактивном терминале и на loopback:
    в CI и в скриптах браузер не нужен. `--open` форсирует, `--no-open`
    выключает.
    """
    if getattr(args, "no_open", False):
        return False
    if getattr(args, "open", False):
        return True
    is_tty = sys.stdout.isatty() if interactive is None else interactive
    return is_tty and is_loopback(args.host)


def is_loopback(host: str) -> bool:
    """Слушать без токена можно только на петле."""
    return host in {"localhost", "::1", "[::1]"} or host.startswith("127.")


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


def journal_for(config: Config) -> Journal:
    """Журнал правок рядом с данными хранилища."""
    base = config.data.parent if config.data is not None else Path.cwd()
    return Journal(journal_path_for(base))


def build_patches(args: argparse.Namespace) -> list[FacetPatch]:
    """Операции из аргументов `patch`: set/add/unset."""
    patches: list[FacetPatch] = []
    for token in args.set:
        axis, _, raw = token.partition("=")
        patches.append(FacetPatch(axis=axis, mode="set", values=tuple(_split_values(raw))))
    for token in args.add:
        axis, _, raw = token.partition("=")
        patches.append(FacetPatch(axis=axis, mode="add", values=tuple(_split_values(raw))))
    for axis in args.unset:
        patches.append(FacetPatch(axis=axis, mode="unset"))
    if not patches:
        raise CliError("нужен хотя бы один из --set, --add, --unset")
    return patches


def _split_values(raw: str) -> list[str]:
    values = [piece.strip() for piece in raw.split(",") if piece.strip()]
    if not values:
        raise CliError("операция требует хотя бы одно значение")
    return values


async def run_patch(args: argparse.Namespace, product: Product, config: Config) -> int:
    """Массовая правка: dry-run по умолчанию, журнал — только на `--apply`."""
    patches = build_patches(args)
    query = Query(all=tuple(parse_filter(token) for token in args.filter))
    result = await product.core.query(query)
    if not result.ids:
        print("ничего не найдено")
        return 0
    print(f"объектов под фильтром: {result.total}")

    if not args.apply:
        print("dry-run: ничего не записано (--apply, чтобы применить)")
        return 0

    outcome = await journaled_patch(
        product.core.storage,
        journal_for(config),
        result.ids,
        patches,
        force=args.force,
    )
    print(f"изменено: {len(outcome.changed)}, конфликтов: {len(outcome.conflicts)}")
    if outcome.skipped:
        axes = sorted({axis for _, axis in outcome.skipped})
        print(
            "пропущено (фасет принадлежит источнику): "
            + ", ".join(axes)
            + " · перезаписать можно с --force"
        )
    for conflict in outcome.conflicts[:10]:
        print(f"  конфликт: {conflict}")
    if outcome.errors and not outcome.changed:
        print_errors(list(outcome.errors))
        return 2
    return 0


async def run_undo(args: argparse.Namespace, product: Product, config: Config) -> int:
    """Откат последних журнальных правок."""
    journal = journal_for(config)
    done = 0
    for _ in range(max(1, args.steps)):
        try:
            entry = await undo_last(product.core.storage, journal)
        except JournalError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
        if entry is None:
            break
        done += 1
        print(f"отменено: {entry.kind} {entry.entity_id}")
    if not done:
        print("журнал пуст — откатывать нечего")
        return 0
    print(f"откачено записей: {done}")
    return 0


async def run_init(args: argparse.Namespace) -> int:
    """Создать конфиг и схему из шаблона (ROADMAP §1).

    Шаблон не создаёт объектов: только `agoralar.toml` и оси/скаляры в
    хранилище. Оси неизменяемы (DOMAIN A4), поэтому повторный запуск умеет
    только добавлять недостающие — существующие пропускаются с сообщением.
    """
    if args.list_templates:
        for template in available_templates():
            print(template.describe())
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
            Config(store=template.store, plugins=dict(template.plugins)),
            target,
        )
        print(f"config {target} created from template {template.name}")

    config = load_config(target)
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


def _open_project(args: argparse.Namespace) -> Path | None:
    """Зарегистрировать папку как проект: маркер, недавние, конфиг (5.4)."""
    from nu.psi.contracts.beta import inspect_project, remember_project, write_marker

    project = inspect_project(Path(args.path))
    if not project.has_config:
        print(
            f"error: в {project.path} нет agoralar.toml — создайте проект: "
            "agoralar init --template video-archive",
            file=sys.stderr,
        )
        return None
    marker = write_marker(project)
    items = remember_project(project.path)
    print(f"проект: {project.path}")
    print(f"конфиг: {project.config}")
    print(f"маркер: {marker if marker is not None else '—'}")
    print(f"недавних: {len(items)}")
    return project.config


async def run(args: argparse.Namespace) -> int:
    if args.command == "open-project":
        config_path = _open_project(args)
        if config_path is None:
            return 2
        if args.no_serve:
            return 0
        # Дальше — обычный serve, но с конфигом выбранной папки.
        args.command = "serve"
        args.config = config_path
        args.host = "127.0.0.1"
        args.token = None
        args.allow_origin = []
        args.ui = None
        args.open = True
        args.no_open = False

    if args.command == "init":
        return await run_init(args)

    config = resolve_config(args)
    store = args.store or config.store
    options = {"path": str(args.data)} if args.data is not None else {}
    product = build_product(store, options, config=config)

    if args.command == "config-show":
        print(render_config_state(config, args.config))
        return 0

    if args.command == "store-use":
        return use_store(args, config)

    if args.command == "schema-show":
        print(render_schema(await product.core.schema(), args.json))
        return 0

    if args.command == "schema-add-axis":
        axis = AxisDefinition(
            name=args.name,
            kind=args.kind,
            multi=args.multi,
            target=args.target,
            strict=args.strict,
            values=tuple(args.value),
        )
        errors = await product.core.add_axis(axis)
        if errors:
            print_errors(errors)
            return 2
        print(f"axis {axis.name} added")
        return 0

    if args.command == "schema-add-scalar":
        scalar = ScalarDefinition(name=args.name, searchable=args.searchable)
        errors = await product.core.add_scalar(scalar)
        if errors:
            print_errors(errors)
            return 2
        print(f"scalar {scalar.name} added")
        return 0

    if args.command == "put":
        entity = await build_entity(await product.core.schema(), args, product)
        before = await product.core.get(entity.id)
        errors = await product.core.upsert(entity)
        if errors:
            print_errors(errors)
            return 2
        after = await product.core.get(entity.id)
        journal_for(config).append([make_entry("put", before, after)])
        print(f"stored {entity.id}")
        return 0

    if args.command == "show":
        found = await product.core.get(EntityId(args.id))
        if found is None:
            print(f"not found: {args.id}", file=sys.stderr)
            return 1
        print(found.model_dump_json(indent=2) if args.json else found.model_dump_json())
        return 0

    if args.command == "query":
        print(render_result(await product.core.query(build_query(args)), args.json))
        return 0

    if args.command == "patch":
        return await run_patch(args, product, config)

    if args.command == "undo":
        return await run_undo(args, product, config)

    if args.command == "export-symlinks":
        group_by = [piece.strip() for piece in args.group_by.split(",") if piece.strip()]
        entities = await product.core.storage.list_entities()
        plan = plan_export(
            entities,
            group_by,
            output_root=args.output,
            source_root=args.source_root or source_root_from_config(config),
            multi=args.multi,
            name_scalar=args.name_scalar,
        )
        print(render_plan(plan))
        if not args.apply:
            print("dry-run: ссылки не созданы (--apply, чтобы применить)")
            return 0
        result = apply_export(plan, force=args.force, hardlink=args.hardlink)
        print(
            f"created {result.created}, existing {result.existing}, "
            f"conflicts {len(result.conflicts)}"
        )
        for conflict in result.conflicts[:10]:
            print(f"  конфликт: {conflict} уже существует и указывает в другое место")
        return 0

    if args.command == "visualize":
        from nu.gamma._internal.visualize import collect, render

        schema = await product.core.schema()
        entities = await product.core.storage.list_entities(include_deleted=True)
        artifacts = await product.core.storage.list_artifacts()
        report = collect(product.store, schema, entities, artifacts)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(render(report), encoding="utf-8")
        print(f"report {args.output}: {report.total} объектов, {len(report.axes)} осей")
        return 0

    if args.command == "similar":
        from nu.psi.contracts.beta import (
            IAnalyzer,
            SimilarityUnavailableError,
            similar_entity,
            similar_text,
        )

        where = (
            Query(all=tuple(parse_filter(token) for token in args.filter)) if args.filter else None
        )
        try:
            if args.text is not None:
                name = args.embedder or "hashing"
                analyzer = product.registry.create(name, product.plugins.get(name, {}))
                if not isinstance(analyzer, IAnalyzer):
                    raise CliError(f"плагин {name!r} не анализатор-эмбеддер")
                hits = await similar_text(
                    product.core.storage,
                    name,
                    analyzer,
                    args.text,
                    k=args.k,
                    min_score=args.min_score,
                    where=where,
                )
            else:
                hits = await similar_entity(
                    product.core.storage,
                    EntityId(args.id),
                    k=args.k,
                    min_score=args.min_score,
                    where=where,
                )
        except SimilarityUnavailableError as error:
            raise CliError(str(error)) from error
        if args.json:
            print(json.dumps([hit.model_dump() for hit in hits], ensure_ascii=False, indent=2))
        else:
            print(f"# total={len(hits)}")
            for hit in hits:
                print(f"{hit.score:.4f} {hit.id}")
        return 0

    if args.command == "links":
        storage = product.core.storage
        if not isinstance(storage, IReferenceIndex):
            print(
                f"error: хранилище {product.store!r} не умеет обход ссылок "
                "(нет Capability.TRAVERSE_REFERENCES)",
                file=sys.stderr,
            )
            return 2
        incoming = await storage.references_to(
            EntityId(args.id),
            args.axis or None,
            include_deleted=args.include_deleted,
        )
        if args.json:
            print(
                json.dumps(
                    [link.model_dump() for link in incoming],
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            print(f"# total={len(incoming)}")
            for link in incoming:
                print(f"{link.axis} <- {link.entity_id}")
        return 0

    if args.command == "store-use":
        return use_store(args, config)

    if args.command == "desktop":
        from nu.gamma._internal.desktop import DesktopUnavailableError, run_desktop

        try:
            run_desktop(product, port=args.port, browser=args.browser)
        except DesktopUnavailableError as error:
            raise CliError(str(error)) from error
        return 0

    if args.command == "serve":
        from nu.psi.contracts.gamma import HttpResolver

        token = serve_token(args)
        if token is None and not is_loopback(args.host):
            raise CliError(
                f"refusing to listen on {args.host} without auth: set --token or AGORALAR_TOKEN"
            )
        from nu.gamma.public.ui import describe_ui, resolve_ui

        choice = resolve_ui(args.ui)
        if choice.source == "builtin":
            warn_builtin_ui()
        elif choice.source == "incompatible":
            print(f"warning: {describe_ui(choice)}", file=sys.stderr)
        ui_dir = choice.path if choice.usable else None
        if ui_dir is not None and not (ui_dir / "index.html").is_file():
            raise CliError(f"--ui: в {ui_dir} нет index.html")
        if choice.source != "directory":
            print(f"ui: {describe_ui(choice)}", file=sys.stderr)
        resolver = HttpResolver()
        api = resolver.make_http_api(
            product,
            token=token,
            allow_origins=args.allow_origin,
            ui_dir=ui_dir,
            ui_description=describe_ui(choice),
        )
        api.start_autosync()
        resolver.serve(api, args.host, args.port, open_browser=should_open_browser(args))
        return 0

    if args.command == "extract":
        return await run_extract(args, product, config)

    if args.command == "analyze":
        return await run_analyze(args, product, config)

    if args.command == "sync":
        return await run_sync(args, product, config)

    if args.command == "watch":
        return await run_watch(args, product, config)

    if args.command == "plugins-list":
        print(render_plugins(product, args.json))
        return 0

    if args.command == "artifact-put":
        return await put_artifact(args, product)

    if args.command == "artifact-get":
        return await get_artifact(args, product)

    if args.command == "artifact-list":
        print(render_artifacts(await product.core.list_artifacts(), args.json))
        return 0

    if args.command == "artifact-remove":
        return await remove_artifact(args, product)

    if args.command == "artifact-gc":
        return await collect_artifacts(args, product)

    raise CliError(f"unknown command {args.command!r}")  # pragma: no cover - защита


# ------------------------------------------------------------------ парсер


def warn_builtin_ui(stream: TextIO | None = None) -> None:
    """Встроенный UI — deprecated (ADR-0023 S4): подсказать внешний проект."""
    print(
        "warning: встроенный UI устарел (deprecated). Соберите agoralar-ui "
        "(`npm run build`) и запустите `agoralar serve --ui dist "
        "--allow-origin <origin>`",
        file=stream or sys.stderr,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agoralar", description="AgoraLar — оболочка AxisLar")
    parser.add_argument(
        "--store",
        default=None,
        help="бэкенд хранилища: memory (ядро) или плагин из реестра (json); "
        "по умолчанию — из конфига",
    )
    parser.add_argument("--data", type=Path, help="файл данных для файловых бэкендов")
    parser.add_argument("--config", type=Path, help="путь к agoralar.toml")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init = subparsers.add_parser("init", help="создать конфиг и схему из шаблона")
    init.add_argument("--template", help="имя шаблона (список: --list)")
    init.add_argument("--list", dest="list_templates", action="store_true", help="показать шаблоны")
    init.add_argument(
        "--force",
        action="store_true",
        help="конфиг уже есть: добавить недостающие оси вместо отказа",
    )
    init.set_defaults(command="init")

    export = subparsers.add_parser("export", help="экспорт представлений (дерево симлинков)")
    export.add_argument("--format", default="symlinks", choices=("symlinks",))
    export.add_argument("--group-by", required=True, help="оси через запятую: collection,section")
    export.add_argument("--output", type=Path, default=Path("views"), help="куда писать дерево")
    export.add_argument(
        "--source-root", type=Path, help="корень файлов источника (иначе из конфига)"
    )
    export.add_argument(
        "--multi",
        choices=("first", "all", "join"),
        default="first",
        help="мультизначные оси: первое значение, все или склейка",
    )
    export.add_argument("--name-scalar", default="filename", help="скаляр с именем файла")
    export.add_argument("--hardlink", action="store_true", help="жёсткие ссылки вместо симлинков")
    export.add_argument("--force", action="store_true", help="писать в непустой каталог")
    export.add_argument("--apply", action="store_true", help="создать ссылки (иначе dry-run)")
    export.set_defaults(command="export-symlinks")

    patch = subparsers.add_parser("patch", help="массовая правка объектов по фильтру")
    patch.add_argument("--filter", action="append", default=[], help="axis:op=values")
    patch.add_argument("--set", action="append", default=[], metavar="AXIS=V1,V2")
    patch.add_argument("--add", action="append", default=[], metavar="AXIS=V1,V2")
    patch.add_argument("--unset", action="append", default=[], metavar="AXIS")
    patch.add_argument("--apply", action="store_true", help="записать (иначе dry-run)")
    patch.add_argument(
        "--force",
        action="store_true",
        help="перезаписать фасеты источника и забрать владение (owners=user)",
    )
    patch.set_defaults(command="patch")

    undo = subparsers.add_parser("undo", help="откатить последнюю правку из журнала")
    undo.add_argument("--steps", type=int, default=1, help="сколько записей откатить")
    undo.set_defaults(command="undo")

    visualize = subparsers.add_parser("visualize", help="автономный HTML-отчёт о хранилище")
    visualize.add_argument(
        "--output",
        type=Path,
        default=Path("agoralar-report.html"),
        help="куда записать отчёт (по умолчанию agoralar-report.html)",
    )
    visualize.set_defaults(command="visualize")

    similar = subparsers.add_parser("similar", help="похожие объекты или текст (эмбеддинги)")
    source = similar.add_mutually_exclusive_group(required=True)
    source.add_argument("--id", help="id объекта-источника")
    source.add_argument("--text", help="текст запроса (вектор считает эмбеддер)")
    similar.add_argument("--embedder", help="имя анализатора-эмбеддера (по умолчанию hashing)")
    similar.add_argument("--k", type=int, default=10, help="сколько соседей вернуть")
    similar.add_argument("--min-score", type=float, dest="min_score", help="минимальный косинус")
    similar.add_argument("--filter", action="append", default=[], help="axis:op=v1,v2")
    similar.add_argument("--json", action="store_true")
    similar.set_defaults(command="similar")

    links = subparsers.add_parser("links", help="кто ссылается на объект")
    links.add_argument("--id", required=True, help="id объекта")
    links.add_argument("--axis", action="append", default=[], help="ограничить осью")
    links.add_argument(
        "--include-deleted", dest="include_deleted", action="store_true", help="включая tombstone"
    )
    links.add_argument("--json", action="store_true")
    links.set_defaults(command="links")

    schema = subparsers.add_parser("schema", help="работа со схемой")
    schema_sub = schema.add_subparsers(dest="schema_command", required=True)
    show = schema_sub.add_parser("show", help="показать схему")
    show.add_argument("--json", action="store_true")
    show.set_defaults(command="schema-show")

    add_axis = schema_sub.add_parser("add-axis", help="добавить ось")
    add_axis.add_argument("--name", required=True)
    add_axis.add_argument("--kind", required=True, choices=[item.value for item in AxisKind])
    add_axis.add_argument("--multi", action="store_true")
    add_axis.add_argument("--target")
    add_axis.add_argument("--strict", action="store_true")
    add_axis.add_argument("--value", action="append", default=[], help="значение словаря")
    add_axis.set_defaults(command="schema-add-axis")

    add_scalar = schema_sub.add_parser("add-scalar", help="добавить скаляр")
    add_scalar.add_argument("--name", required=True)
    add_scalar.add_argument("--searchable", action="store_true")
    add_scalar.set_defaults(command="schema-add-scalar")

    extract = subparsers.add_parser(
        "extract", help="извлечь факты из артефакта объекта (extractor-плагин)"
    )
    extract.add_argument("--id", required=True)
    extract.add_argument("--extractor", help="имя плагина; по умолчанию первый найденный")
    extract.add_argument("--role", help="какую роль артефакта брать")
    extract.add_argument("--apply", action="store_true", help="записать факты в объект")
    extract.set_defaults(command="extract")

    analyze = subparsers.add_parser("analyze", help="производные артефакты анализатором")
    analyze.add_argument("--analyzer", default="text", help="имя плагина-анализатора")
    analyze.add_argument("--input-role", default="original", help="роль входного артефакта")
    analyze.add_argument("--output-role", help="подсказка: готовую роль не пересчитывать")
    analyze.add_argument("--option", action="append", default=[], metavar="KEY=VALUE")
    analyze.add_argument("--force", action="store_true", help="пересчитать даже готовое")
    analyze.add_argument("--apply", action="store_true", help="записать (иначе dry run)")
    analyze.set_defaults(command="analyze")

    artifact = subparsers.add_parser("artifact", help="артефакты: байты по хэшу")
    artifact_sub = artifact.add_subparsers(dest="artifact_command", required=True)
    artifact_put = artifact_sub.add_parser("put", help="положить файл")
    artifact_put.add_argument("file", type=Path)
    artifact_put.add_argument("--media-type", dest="media_type", required=True)
    artifact_put.set_defaults(command="artifact-put")
    artifact_get = artifact_sub.add_parser("get", help="получить байты")
    artifact_get.add_argument("hash")
    artifact_get.add_argument("--out", type=Path, help="файл для байтов (иначе base64)")
    artifact_get.set_defaults(command="artifact-get")
    artifact_ls = artifact_sub.add_parser("ls", help="список артефактов")
    artifact_ls.add_argument("--json", action="store_true")
    artifact_ls.set_defaults(command="artifact-list")
    artifact_rm = artifact_sub.add_parser("rm", help="удалить неиспользуемый артефакт")
    artifact_rm.add_argument("hash")
    artifact_rm.set_defaults(command="artifact-remove")
    artifact_gc = artifact_sub.add_parser(
        "gc", help="удалить артефакты, на которые никто не ссылается"
    )
    artifact_gc.add_argument("--apply", action="store_true", help="действительно удалить")
    artifact_gc.set_defaults(command="artifact-gc")

    put = subparsers.add_parser("put", help="записать объект")
    put.add_argument("--id", required=True)
    put.add_argument("--kind", required=True, help="вид объекта: edit, note, ...")
    put.add_argument("--scalar", action="append", default=[], help="name=value")
    put.add_argument("--facet", action="append", default=[], help="axis=v1,v2")
    put.add_argument("--artifact", action="append", default=[], help="role=hash")
    put.set_defaults(command="put")

    show_entity = subparsers.add_parser("show", help="показать объект")
    show_entity.add_argument("--id", required=True)
    show_entity.add_argument("--json", action="store_true")
    show_entity.set_defaults(command="show")

    query = subparsers.add_parser("query", help="выполнить запрос")
    query.add_argument("--filter", action="append", default=[], help="axis:op=v1,v2")
    query.add_argument("--limit", type=int)
    query.add_argument("--offset", type=int, default=0)
    query.add_argument("--json", action="store_true")
    query.set_defaults(command="query")

    store = subparsers.add_parser("store", help="активное хранилище")
    store_sub = store.add_subparsers(dest="store_command", required=True)
    store_show = store_sub.add_parser("show", help="показать конфиг")
    store_show.set_defaults(command="config-show")
    store_use = store_sub.add_parser("use", help="выбрать хранилище и записать конфиг")
    store_use.add_argument("name")
    store_use.add_argument("--data", type=Path, dest="store_data")
    store_use.set_defaults(command="store-use")

    serve = subparsers.add_parser("serve", help="HTTP-интерфейс продукта")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument(
        "--ui",
        metavar="DIR",
        help="каталог внешнего интерфейса вместо встроенного (ADR-0023)",
    )
    serve.add_argument(
        "--allow-origin",
        action="append",
        default=[],
        metavar="ORIGIN",
        help="разрешить CORS для внешнего UI (например http://127.0.0.1:5173)",
    )
    browser = serve.add_mutually_exclusive_group()
    browser.add_argument("--open", action="store_true", help="открыть интерфейс в браузере")
    browser.add_argument(
        "--no-open", dest="no_open", action="store_true", help="не открывать браузер"
    )
    serve.add_argument(
        "--token",
        help="bearer-токен HTTP; иначе берётся из AGORALAR_TOKEN. "
        "Без токена сервер слушает только loopback",
    )
    serve.set_defaults(command="serve")

    open_project = subparsers.add_parser(
        "open", help="открыть папку-проект (маркер, недавние, запуск сервера)"
    )
    open_project.add_argument("path", help="папка с agoralar.toml")
    open_project.add_argument("--port", type=int, default=8000)
    open_project.add_argument(
        "--no-serve", action="store_true", help="только зарегистрировать, сервер не поднимать"
    )
    open_project.set_defaults(command="open-project")

    desktop = subparsers.add_parser(
        "desktop", help="локальное окно с интерфейсом (нужен agoralar[desktop])"
    )
    desktop.add_argument("--port", type=int, default=0, help="0 — свободный порт")
    desktop.add_argument(
        "--browser",
        action="store_true",
        help="открыть интерфейс в браузере вместо окна (диагностика webview)",
    )
    desktop.set_defaults(command="desktop")

    sync = subparsers.add_parser("sync", help="синхронизировать хранилище с источником")
    sync.add_argument("--source", default="filesystem", help="имя плагина-источника")
    sync.add_argument("--root", type=Path, help="корень источника (для filesystem)")
    sync.add_argument("--source-id", dest="source_id", help="стабильный id источника")
    sync.add_argument("--levels", help="оси по уровням каталогов через запятую")
    sync.add_argument("--code", action="append", default=[], help="CODE=section для сверки")
    sync.add_argument(
        "--option",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="параметр плагина-источника (перекрывает конфиг)",
    )
    sync.add_argument("--incomplete", action="store_true", help="скан неполный: не удалять")
    sync.add_argument("--apply", action="store_true", help="применить план (иначе dry run)")
    sync.add_argument("--state-file", type=Path, help="файл истории прогонов")
    sync.set_defaults(command="sync")

    watch = subparsers.add_parser("watch", help="периодическая синхронизация")
    watch.add_argument("--source", default="filesystem")
    watch.add_argument("--root", type=Path)
    watch.add_argument("--source-id", dest="source_id")
    watch.add_argument("--levels")
    watch.add_argument("--code", action="append", default=[])
    watch.add_argument("--option", action="append", default=[], metavar="KEY=VALUE")
    watch.add_argument("--incomplete", action="store_true")
    watch.add_argument("--apply", action="store_true")
    watch.add_argument("--state-file", type=Path)
    watch.add_argument("--interval", type=float, default=60.0, help="пауза между прогонами, с")
    watch.add_argument("--iterations", type=int, default=0, help="0 — бесконечно")
    watch.set_defaults(command="watch")

    plugins = subparsers.add_parser("plugins", help="плагины")
    plugins_sub = plugins.add_subparsers(dest="plugins_command", required=True)
    plugins_list = plugins_sub.add_parser("list", help="список плагинов")
    plugins_list.add_argument("--json", action="store_true")
    plugins_list.set_defaults(command="plugins-list")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Точка входа CLI. Возвращает код выхода."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        return asyncio.run(run(args))
    except (CliError, ConfigError, ExportError, ParseError, UnknownPluginError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    except StorageQueryError as error:  # движок отказал: запрос не прошёл валидацию
        print_errors(error.errors)
        return 2
    except RuntimeError as error:  # ошибки бэкендов-плагинов (JsonStoreError и др.)
        print(f"error: {error}", file=sys.stderr)
        return 2
    except ValueError as error:  # DTO-валидация ввода
        print(f"error: {error}", file=sys.stderr)
        return 2


__all__ = [
    "build_parser",
    "main",
    "parse_facet",
    "parse_filter",
    "parse_scalar",
    "render_plugins",
    "render_result",
    "render_schema",
]
