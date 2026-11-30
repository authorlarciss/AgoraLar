"""Проект как папка: маркер `project.agoralar` и список недавних (5.4).

«Проект» — каталог, в котором лежит `agoralar.toml`. Маркер рядом с ним нужен
файловому менеджеру: по нему настраивается ассоциация «двойной клик →
`agoralar open`». Недавние — состояние приложения, а не пользователя: список
ведёт продукт, человек его не редактирует (ADR-0020).

Путь приходит только из `agoralar open` или из моста оболочки. Через HTTP —
никогда: это позволило бы чужой странице читать файловую систему.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

#: Имя файла-маркера рядом с `agoralar.toml`.
PROJECT_MARKER = "project.agoralar"

#: Имя конфига проекта.
CONFIG_NAME = "agoralar.toml"

#: Сколько недавних проектов помнить.
RECENT_LIMIT = 10


def state_dir() -> Path:
    """Каталог состояния приложения: `$XDG_STATE_HOME/agoralar` или `~/.local/state`."""
    base = os.environ.get("AGORALAR_STATE_HOME")
    if base:
        return Path(base)
    xdg = os.environ.get("XDG_STATE_HOME")
    if xdg:
        return Path(xdg) / "agoralar"
    return Path.home() / ".local" / "state" / "agoralar"


def recent_path() -> Path:
    return state_dir() / "recent.json"


@dataclass(frozen=True, slots=True)
class RecentProject:
    """Недавний проект для списка в интерфейсе."""

    path: str
    name: str
    exists: bool
    has_config: bool


@dataclass(frozen=True, slots=True)
class Project:
    """Открытый проект: папка, конфиг и состояние маркера."""

    path: Path
    has_config: bool
    has_marker: bool

    @property
    def config(self) -> Path | None:
        return self.path / CONFIG_NAME if self.has_config else None


def inspect(path: Path) -> Project:
    """Что за папка: проект с конфигом, помеченный или пустая."""
    target = Path(path).expanduser().resolve()
    return Project(
        path=target,
        has_config=(target / CONFIG_NAME).is_file(),
        has_marker=(target / PROJECT_MARKER).is_file(),
    )


def list_projects() -> tuple[RecentProject, ...]:
    """Недавние проекты с состоянием: существует ли папка и есть ли конфиг."""
    items: list[RecentProject] = []
    for raw in load_recent():
        path = Path(raw)
        items.append(
            RecentProject(
                path=raw,
                name=path.name or raw,
                exists=path.is_dir(),
                has_config=(path / CONFIG_NAME).is_file(),
            )
        )
    return tuple(items)


def write_marker(project: Project) -> Path | None:
    """Положить маркер рядом с конфигом; без конфига проект не помечаем."""
    if not project.has_config:
        return None
    marker = project.path / PROJECT_MARKER
    if marker.exists():
        return marker
    payload: dict[str, Any] = {"product": "agoralar", "marker": 1}
    marker.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")
    return marker


def load_recent() -> list[str]:
    """Недавние проекты: последний открытый — первым."""
    path = recent_path()
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = payload.get("recent") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return []
    return [str(item) for item in items if isinstance(item, str)]


def remember(path: Path) -> list[str]:
    """Запомнить открытый проект: без дублей, свежие первыми, с потолком."""
    target = str(Path(path).expanduser().resolve())
    items = [item for item in load_recent() if item != target]
    items.insert(0, target)
    items = items[:RECENT_LIMIT]
    destination = recent_path()
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps({"recent": items}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return items


__all__ = [
    "CONFIG_NAME",
    "PROJECT_MARKER",
    "RECENT_LIMIT",
    "Project",
    "RecentProject",
    "list_projects",
    "inspect",
    "load_recent",
    "recent_path",
    "remember",
    "state_dir",
    "write_marker",
]


def ensure_writable(mode: str) -> None:
    """В режиме просмотра правка модели запрещена (ADR-0034 §1)."""
    if mode == "viewer":
        raise PermissionError(
            "режим viewer: правка модели запрещена; включите internal, чтобы менять данные"
        )
