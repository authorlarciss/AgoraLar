"""CLI: диспетчер команд. Только выбор сценария, без логики."""

from __future__ import annotations

import argparse

from nu.beta.public.projects import ProjectRegistry
from nu.beta.public.settings import load_settings
from nu.gamma._internal.commands.analysis import run_analyze, run_extract, run_similar
from nu.gamma._internal.commands.artifacts import (
    collect_artifacts,
    get_artifact,
    put_artifact,
    remove_artifact,
    render_artifacts,
)
from nu.gamma._internal.commands.common import CliError, resolve_config
from nu.gamma._internal.commands.config import render_plugins, use_store
from nu.gamma._internal.commands.copy import run_copy
from nu.gamma._internal.commands.export import run_export, run_visualize
from nu.gamma._internal.commands.files import run_files_sync
from nu.gamma._internal.commands.form import run_form
from nu.gamma._internal.commands.init import run_init
from nu.gamma._internal.commands.links import run_links
from nu.gamma._internal.commands.materialize import run_materialize
from nu.gamma._internal.commands.migrate import run_migrate
from nu.gamma._internal.commands.objects import (
    run_config_show,
    run_put,
    run_query,
    run_schema,
    run_show,
)
from nu.gamma._internal.commands.patch import run_patch, run_undo
from nu.gamma._internal.commands.project import _open_project
from nu.gamma._internal.commands.projects import (
    run_project,
    run_project_import,
    run_project_sync,
)
from nu.gamma._internal.commands.reindex import run_reindex
from nu.gamma._internal.commands.rename import run_rename
from nu.gamma._internal.commands.serve import run_desktop_cmd, run_serve
from nu.gamma._internal.commands.sources import run_source, run_source_scan
from nu.gamma._internal.commands.sync import run_sync, run_watch
from nu.gamma._internal.commands.tree import (
    run_tree_analyze,
    run_tree_apply,
    run_tree_export,
)
from nu.psi.product import build_product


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

    if args.command == "tree":
        if args.tree_command == "apply":
            return run_tree_apply(args)
        if args.tree_command == "export":
            return await run_tree_export(args)
        return run_tree_analyze(args)

    if args.command == "serve" and getattr(args, "project", None):
        from dataclasses import replace

        registry = ProjectRegistry()
        record = registry.get(str(args.project))
        if record is None:
            raise CliError(f"unknown project: {args.project!r}")
        registry.touch(record.id)
        settings = load_settings(record.data_dir)
        project_config = settings.as_config(store="sqlite", data=record.vault_path)
        project_config = replace(
            project_config,
            plugins=project_config.plugins
            or {"filesystem": {"root": str(record.path), "source_id": record.id}},
            sync={"source": "filesystem"},
        )
        project_product = build_product(
            "sqlite", {"path": str(record.vault_path)}, config=project_config
        )
        return await run_serve(
            args, replace(project_product, base=record.path or record.data_dir), project_config
        )

    if args.command == "project-sync":
        return await run_project_sync(args)
    if args.command == "project-import":
        return await run_project_import(args)
    if str(args.command).startswith("project-"):
        return run_project(args)
    if args.command == "source-scan":
        return await run_source_scan(args)
    if str(args.command).startswith("source-"):
        return run_source(args)

    config = resolve_config(args)
    store = args.store or config.store
    options = {"path": str(args.data)} if args.data is not None else {}
    product = build_product(store, options, config=config)

    if args.command == "files":
        return await run_files_sync(args, product)

    if args.command == "form":
        return await run_form(args, product)

    if args.command == "rename":
        return await run_rename(args, product)

    if args.command == "reindex":
        return await run_reindex(args, product)

    if args.command == "materialize":
        return await run_materialize(args, product)

    if args.command == "migrate":
        return await run_migrate(args, product)

    if args.command == "copy":
        return await run_copy(args, product)

    if args.command == "config-show":
        return await run_config_show(args, config)

    if args.command == "store-use":
        return use_store(args, config)

    if args.command in {"schema-show", "schema-add-axis", "schema-add-scalar"}:
        return await run_schema(args, product)

    if args.command == "put":
        return await run_put(args, product, config)

    if args.command == "show":
        return await run_show(args, product)

    if args.command == "query":
        return await run_query(args, product)

    if args.command == "patch":
        return await run_patch(args, product, config)

    if args.command == "undo":
        return await run_undo(args, product, config)

    if args.command == "export-symlinks":
        return await run_export(args, product, config)

    if args.command == "visualize":
        return await run_visualize(args, product)

    if args.command == "similar":
        return await run_similar(args, product)

    if args.command == "links":
        return await run_links(args, product)

    if args.command == "desktop":
        return run_desktop_cmd(args, product)

    if args.command == "serve":
        return await run_serve(args, product, config)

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
