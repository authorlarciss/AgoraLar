"""Модуль CLI: папки-проекты."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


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
