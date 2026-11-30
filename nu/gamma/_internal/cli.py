"""CLI продукта: тонкий клиент над `Product`.

Здесь нет доменной логики: разбор аргументов, вызов контрактов ядра,
печать. Типизация значений по схеме — в ядре, выбор бэкенда — в реестре.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Sequence

from axislar_core.contracts import (
    StorageQueryError,
)

from nu.gamma._internal.commands.analysis import (
    run_analyze as run_analyze,
)
from nu.gamma._internal.commands.analysis import (
    run_extract as run_extract,
)
from nu.gamma._internal.commands.analysis import run_similar as run_similar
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
from nu.gamma._internal.commands.dispatch import run as run
from nu.gamma._internal.commands.export import run_export as run_export
from nu.gamma._internal.commands.export import run_visualize as run_visualize
from nu.gamma._internal.commands.init import (
    run_init as run_init,
)
from nu.gamma._internal.commands.links import run_links as run_links
from nu.gamma._internal.commands.objects import run_config_show as run_config_show
from nu.gamma._internal.commands.objects import run_put as run_put
from nu.gamma._internal.commands.objects import run_query as run_query
from nu.gamma._internal.commands.objects import run_schema as run_schema
from nu.gamma._internal.commands.objects import run_show as run_show
from nu.gamma._internal.commands.parser import build_parser as build_parser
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
from nu.gamma._internal.commands.serve import run_desktop_cmd as run_desktop_cmd
from nu.gamma._internal.commands.serve import run_serve as run_serve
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
)
from nu.psi.contracts.beta import (
    UnknownPluginError,
)
from nu.psi.contracts.iota import (
    ConfigError,
    ParseError,
    parse_filter,
)

#: Размер куска при потоковой отдаче артефакта в CLI.
CLI_STREAM_CHUNK = 1 << 20


# ------------------------------------------------------------------ разбор


# ------------------------------------------------------------------- печать


# ------------------------------------------------------------------ команды


# ------------------------------------------------------------------ парсер


def main(argv: Sequence[str] | None = None) -> int:
    """Точка входа CLI. Возвращает код выхода."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        return asyncio.run(run(args))
    except PermissionError as error:  # viewer: правка модели запрещена (ADR-0034)
        print(f"error: {error}", file=sys.stderr)
        return 2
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
