"""CLI: разбор аргументов. Только структура команд, без логики."""

from __future__ import annotations

import argparse
from pathlib import Path

from axislar_core.contracts import AxisKind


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

    init = subparsers.add_parser(
        "init", help="создать проект из шаблона (по умолчанию — в данных приложения)"
    )
    init.add_argument("--template", help="имя шаблона (список: --list)")
    init.add_argument("--name", help="имя проекта (по умолчанию — имя текущего каталога)")
    init.add_argument(
        "--local",
        action="store_true",
        help="legacy: agoralar.toml в текущей папке (демо и CI)",
    )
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

    files = subparsers.add_parser("files", help="склейка файлов и модели")
    files_sub = files.add_subparsers(dest="files_command", required=True)
    files_sync = files_sub.add_parser("sync", help="reindex, затем materialize")
    files_sync.add_argument("--apply", action="store_true", help="выполнить обе стороны")
    files_sync.add_argument("--data", default=None, help="каталог данных проекта")
    files_sync.add_argument("--view", action="append", default=[], help="name=axis,axis")
    files_sync.add_argument("--blobs", action="store_true", help="выгрузить медиа по хэшу")

    form = subparsers.add_parser("form", help="форма из схемы и проверка значений")
    form.add_argument("--name", default=None, help="имя шаблона")
    form.add_argument("--required", default="", help="обязательные поля через запятую")
    form.add_argument("--check", action="append", default=[], help="поле=значение для проверки")
    form.add_argument("--template", default=None, help="объявленный шаблон из project.toml")
    form.add_argument("--render", action="store_true", help="напечатать заметку по шаблону")
    form.add_argument("--json", action="store_true", help="машинный вывод")

    rename = subparsers.add_parser("rename", help="переименовать объект и ссылки")
    rename.add_argument("--id", default=None, help="идентификатор объекта")
    rename.add_argument("--name", default=None, help="новое отображаемое имя")
    rename.add_argument("--map", default=None, help="файл пар id<TAB>имя для пачки")
    rename.add_argument("--apply", action="store_true", help="записать изменения")
    rename.add_argument("--data", default=None, help="каталог данных проекта")

    reindex = subparsers.add_parser("reindex", help="перечитать заметки в модель")
    reindex.add_argument("--apply", action="store_true", help="записать изменения")
    reindex.add_argument("--data", default=None, help="каталог данных проекта")

    materialize = subparsers.add_parser(
        "materialize", help="записать модель в файлы проекта (ADR-0035)"
    )
    materialize.add_argument("--apply", action="store_true", help="выполнить запись")
    materialize.add_argument(
        "--view", action="append", default=[], help="name=axis,axis — зеркало представления"
    )
    materialize.add_argument("--data", default=None, help="каталог данных проекта")
    materialize.add_argument(
        "--blobs", action="store_true", help="выгрузить медиа по хэшу в media/blobs"
    )

    migrate = subparsers.add_parser("migrate", help="миграция скаляров в оси (ADR-0044)")
    migrate_sub = migrate.add_subparsers(dest="migrate_command", required=True)
    migrate_scalars = migrate_sub.add_parser("scalars", help="перенести скаляры в оси")
    migrate_scalars.add_argument("--apply", action="store_true", help="выполнить перенос")
    migrate_scalars.add_argument(
        "--map", action="append", default=[], help="скаляр=ось (можно несколько)"
    )
    migrate_scalars.add_argument("--json", action="store_true", help="машинный план")

    copy = subparsers.add_parser("copy", help="копия источника в данные проекта (ADR-0034)")
    copy.add_argument("--source", required=True, help="корень источника")
    copy.add_argument("--target", required=True, help="куда копировать")
    copy.add_argument("--apply", action="store_true", help="выполнить копирование")
    copy.add_argument("--move", action="store_true", help="аварийный move вместо copy")
    copy.add_argument(
        "--confirm-move",
        dest="confirm_move",
        action="store_true",
        help="подтверждение необратимого удаления источника",
    )
    copy.add_argument("--force", action="store_true", help="копировать, даже если места мало")
    copy.add_argument("--json", action="store_true", help="машинный план")

    tree = subparsers.add_parser("tree", help="отчёт о структуре дерева (ADR-0041)")
    tree_sub = tree.add_subparsers(dest="tree_command", required=True)
    tree_analyze = tree_sub.add_parser("analyze", help="структура дерева: зоны и выбросы")
    tree_analyze.add_argument("--root", required=True, help="корень источника")
    tree_analyze.add_argument(
        "--suffixes", default="", help="какие расширения считать, через запятую"
    )
    tree_analyze.add_argument("--json", action="store_true", help="машинный вывод")

    tree_apply = tree_sub.add_parser("apply", help="назначить оси поддереву (зона)")
    tree_apply.add_argument("--match", required=True, help="шаблон пути ветви")
    tree_apply.add_argument("--depth", default="", help="имена осей через запятую")
    tree_apply.add_argument("--kind", default=None, help="вид объектов в этой ветви")
    tree_apply.add_argument(
        "--keep-codes", action="store_true", help="не снимать код из названия в этой ветви"
    )
    tree_apply.add_argument("--dry-run", action="store_true", help="показать и не писать")
    tree_apply.add_argument("--config", default=None, help="конфиг проекта")

    tree_export = tree_sub.add_parser("export", help="проекция модели в линейное дерево")
    tree_export.add_argument("--root", required=True, help="куда писать дерево")
    tree_export.add_argument("--depth", default="", help="оси проекции через запятую")
    tree_export.add_argument(
        "--multi",
        choices=("first", "all", "error"),
        default="first",
        help="что делать с мультизначными осями",
    )
    tree_export.add_argument("--dry-run", action="store_true", help="показать и не писать")
    tree_export.add_argument("--json", action="store_true", help="машинный план")
    tree_export.add_argument("--config", default=None, help="конфиг проекта")

    links = subparsers.add_parser("links", help="кто ссылается на объект")
    links.add_argument("--id", required=True, help="id объекта")
    links.add_argument("--axis", action="append", default=[], help="ограничить осью")
    links.add_argument(
        "--include-deleted", dest="include_deleted", action="store_true", help="включая tombstone"
    )
    links.add_argument("--json", action="store_true")
    links.set_defaults(command="links")

    project = subparsers.add_parser("project", help="реестр проектов (ADR-0029)")
    project_sub = project.add_subparsers(dest="project_command", required=True)
    project_add = project_sub.add_parser("add", help="добавить папку в реестр")
    project_add.add_argument("path", type=Path)
    project_add.add_argument("--name")
    project_add.set_defaults(command="project-add")
    project_list = project_sub.add_parser("list", help="список проектов")
    project_list.add_argument("--json", action="store_true")
    project_list.set_defaults(command="project-list")
    project_show = project_sub.add_parser("show", help="запись реестра")
    project_show.add_argument("id")
    project_show.set_defaults(command="project-show")
    project_remove = project_sub.add_parser("remove", help="убрать из реестра")
    project_remove.add_argument("id")
    project_remove.add_argument(
        "--delete-data", dest="delete_data", action="store_true", help="удалить и данные проекта"
    )
    project_remove.set_defaults(command="project-remove")
    project_relink = project_sub.add_parser("relink", help="привязать к новой папке")
    project_relink.add_argument("id")
    project_relink.add_argument("path", type=Path)
    project_relink.set_defaults(command="project-relink")
    project_rename = project_sub.add_parser("rename", help="переименовать (id не меняется)")
    project_rename.add_argument("id")
    project_rename.add_argument("name")
    project_rename.set_defaults(command="project-rename")
    project_sync = project_sub.add_parser(
        "sync", help="синхронизировать импортированный проект с источником (опция)"
    )
    project_sync.add_argument("id")
    project_sync.add_argument("--apply", action="store_true", help="записать изменения")
    project_sync.set_defaults(command="project-sync")
    project_import = project_sub.add_parser(
        "import", help="импортировать источник в новый внутренний проект (ADR-0046)"
    )
    project_import.add_argument("source_id")
    project_import.add_argument("--name", help="имя проекта (по умолчанию — имя источника)")
    project_import.add_argument("--yes", action="store_true", help="без интерактивного вопроса")
    project_import.set_defaults(command="project-import")

    source_cmd = subparsers.add_parser("source", help="реестр внешних источников (ADR-0046)")
    source_sub = source_cmd.add_subparsers(dest="source_command", required=True)
    source_add = source_sub.add_parser("add", help="добавить папку-источник")
    source_add.add_argument("path", type=Path)
    source_add.add_argument("--name", help="имя источника (по умолчанию — имя папки)")
    source_add.add_argument(
        "--template",
        help="шаблон осей для источника (список: agoralar init --list)",
    )
    source_add.set_defaults(command="source-add")
    source_scan = source_sub.add_parser("scan", help="просканировать источник в кэш")
    source_scan.add_argument("id")
    source_scan.set_defaults(command="source-scan")
    source_list = source_sub.add_parser("list", help="список источников")
    source_list.add_argument("--json", action="store_true")
    source_list.set_defaults(command="source-list")
    source_show = source_sub.add_parser("show", help="запись реестра")
    source_show.add_argument("id")
    source_show.set_defaults(command="source-show")
    source_remove = source_sub.add_parser("remove", help="убрать из реестра")
    source_remove.add_argument("id")
    source_remove.add_argument(
        "--delete-cache", dest="delete_cache", action="store_true", help="удалить и кэш индекса"
    )
    source_remove.set_defaults(command="source-remove")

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
        "--project",
        metavar="ID",
        help="обслуживать проект из реестра: его данные и папка как источник",
    )
    serve.add_argument(
        "--ready-json",
        dest="ready_json",
        action="store_true",
        help='напечатать {"port": N} после старта (для оболочки)',
    )
    serve.add_argument(
        "--session-auth",
        dest="session_auth",
        action="store_true",
        help="app-режим: /pair меняет токен на HttpOnly cookie (ADR-0028)",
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
