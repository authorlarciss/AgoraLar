"""CLI продукта: тонкий клиент над `Product`.

Здесь нет доменной логики: разбор аргументов, вызов контрактов ядра,
печать. Типизация значений по схеме — в ядре, выбор бэкенда — в реестре.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from axislar_core.contracts import (
    AxisDefinition,
    AxisKind,
    EntityId,
    IReferenceIndex,
    Query,
    ScalarDefinition,
    StorageQueryError,
)

from nu.gamma._internal.commands.analysis import (
    run_analyze as run_analyze,
)
from nu.gamma._internal.commands.analysis import (
    run_extract as run_extract,
)
from nu.gamma._internal.commands.artifacts import (
    collect_artifacts as collect_artifacts,
)
from nu.gamma._internal.commands.artifacts import (
    get_artifact as get_artifact,
)
from nu.gamma._internal.commands.artifacts import (
    put_artifact as put_artifact,
)
from nu.gamma._internal.commands.artifacts import (
    remove_artifact as remove_artifact,
)
from nu.gamma._internal.commands.artifacts import (
    render_artifacts as render_artifacts,
)
from nu.gamma._internal.commands.common import (
    CliError as CliError,
)
from nu.gamma._internal.commands.common import (
    _split_values as _split_values,
)
from nu.gamma._internal.commands.common import (
    build_artifact_refs as build_artifact_refs,
)
from nu.gamma._internal.commands.common import (
    build_entity as build_entity,
)
from nu.gamma._internal.commands.common import (
    build_query as build_query,
)
from nu.gamma._internal.commands.common import (
    journal_for as journal_for,
)
from nu.gamma._internal.commands.common import (
    parse_facet as parse_facet,
)
from nu.gamma._internal.commands.common import (
    parse_option_value as parse_option_value,
)
from nu.gamma._internal.commands.common import (
    parse_options as parse_options,
)
from nu.gamma._internal.commands.common import (
    parse_scalar as parse_scalar,
)
from nu.gamma._internal.commands.common import (
    print_errors as print_errors,
)
from nu.gamma._internal.commands.common import (
    resolve_config as resolve_config,
)
from nu.gamma._internal.commands.common import (
    source_root_from_config as source_root_from_config,
)
from nu.gamma._internal.commands.config import (
    render_config_state as render_config_state,
)
from nu.gamma._internal.commands.config import (
    render_plugins as render_plugins,
)
from nu.gamma._internal.commands.config import (
    render_result as render_result,
)
from nu.gamma._internal.commands.config import (
    render_schema as render_schema,
)
from nu.gamma._internal.commands.config import (
    use_store as use_store,
)
from nu.gamma._internal.commands.init import (
    run_init as run_init,
)
from nu.gamma._internal.commands.patch import (
    build_patches as build_patches,
)
from nu.gamma._internal.commands.patch import (
    run_patch as run_patch,
)
from nu.gamma._internal.commands.patch import (
    run_undo as run_undo,
)
from nu.gamma._internal.commands.project import (
    _open_project as _open_project,
)
from nu.gamma._internal.commands.serve import (
    is_loopback as is_loopback,
)
from nu.gamma._internal.commands.serve import (
    serve_token as serve_token,
)
from nu.gamma._internal.commands.serve import (
    should_open_browser as should_open_browser,
)
from nu.gamma._internal.commands.serve import (
    warn_builtin_ui as warn_builtin_ui,
)
from nu.gamma._internal.commands.sync import (
    _state_file as _state_file,
)
from nu.gamma._internal.commands.sync import (
    _sync_once as _sync_once,
)
from nu.gamma._internal.commands.sync import (
    _sync_options as _sync_options,
)
from nu.gamma._internal.commands.sync import (
    _warn_dangling as _warn_dangling,
)
from nu.gamma._internal.commands.sync import (
    run_sync as run_sync,
)
from nu.gamma._internal.commands.sync import (
    run_watch as run_watch,
)
from nu.gamma._internal.export import (
    ExportError,
    apply_export,
    plan_export,
    render_plan,
)
from nu.psi.contracts.beta import (
    UnknownPluginError,
    make_entry,
)
from nu.psi.contracts.iota import (
    ConfigError,
    ParseError,
    parse_filter,
)
from nu.psi.product import build_product

#: Размер куска при потоковой отдаче артефакта в CLI.
CLI_STREAM_CHUNK = 1 << 20


# ------------------------------------------------------------------ разбор


# ------------------------------------------------------------------- печать


# ------------------------------------------------------------------ команды


async def run(args: argparse.Namespace) -> int:
    if args.command == "open-project":
        config_path = _open_project(args)
        if config_path is None:
            return 2
        if args.no_serve:
            return 0
        # Дальше — обычный serve, но с конфигом выбранной папки.
        # «Открыть папку» — это окно оболочки, а не браузер.
        args.command = "desktop"
        args.config = config_path
        args.port = args.port
        args.browser = False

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
