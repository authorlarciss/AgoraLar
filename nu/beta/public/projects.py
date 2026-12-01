"""Реестр проектов и каталоги состояния (ADR-0029).

Данные приложения живут вне папки проекта: глобальный `registry.sqlite` и
`projects/<id>/` в XDG-каталоге. В самом проекте продукт ничего не создаёт,
поэтому архивы остаются чистыми. Перемещение папки лечится `relink`: `id`
не зависит от пути, данные не теряются.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

#: Версия схемы реестра. Меняется вместе с миграцией.
SCHEMA_VERSION = 1

#: Имя реестра в data-каталоге.
REGISTRY_NAME = "registry.sqlite"


def data_root() -> Path:
    """Каталог данных: `$AGORALAR_DATA_HOME`, иначе XDG, иначе ~/.local/share."""
    override = os.environ.get("AGORALAR_DATA_HOME")
    if override:
        return Path(override).expanduser()
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg:
        return Path(xdg) / "agoralar"
    return Path.home() / ".local" / "share" / "agoralar"


def config_root() -> Path:
    """Каталог настроек: `$AGORALAR_CONFIG_HOME`, иначе XDG."""
    override = os.environ.get("AGORALAR_CONFIG_HOME")
    if override:
        return Path(override).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg) / "agoralar"
    return Path.home() / ".config" / "agoralar"


def cache_root() -> Path:
    """Каталог кэша: `$AGORALAR_CACHE_HOME`, иначе XDG."""
    override = os.environ.get("AGORALAR_CACHE_HOME")
    if override:
        return Path(override).expanduser()
    xdg = os.environ.get("XDG_CACHE_HOME")
    if xdg:
        return Path(xdg) / "agoralar"
    return Path.home() / ".cache" / "agoralar"


def registry_path() -> Path:
    return data_root() / REGISTRY_NAME


def project_data_dir(project_id: str) -> Path:
    """Каталог данных проекта: `data/projects/<id>` (вне архива)."""
    return data_root() / "projects" / project_id


def _bootstrap(data_dir: Path, name: str) -> None:
    """Создать структуру проекта и project.toml (ADR-0035 §2)."""
    from nu.beta.public.settings import (
        ProjectSettings,
        ensure_layout,
        save_settings,
        settings_path,
    )

    ensure_layout(data_dir)
    if not settings_path(data_dir).is_file():
        save_settings(data_dir, ProjectSettings(name=name))


@dataclass(frozen=True, slots=True)
class ProjectRecord:
    """Запись реестра: проект, его папка и каталог данных."""

    id: str
    path: Path
    name: str
    last_opened: str | None

    @property
    def exists(self) -> bool:
        """Папка проекта на месте (иначе нужен relink)."""
        return self.path.is_dir()

    @property
    def data_dir(self) -> Path:
        return project_data_dir(self.id)

    @property
    def vault_path(self) -> Path:
        return self.data_dir / "vault.sqlite3"


class ProjectRegistry:
    """Глобальный реестр проектов поверх sqlite.

    Одно соединение на операцию: реестр маленький, а долгих транзакций нет.
    """

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or registry_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._migrate()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        return connection

    def _migrate(self) -> None:
        with self._connect() as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS projects ("
                "id TEXT PRIMARY KEY, path TEXT NOT NULL UNIQUE, name TEXT NOT NULL, "
                "last_opened TEXT)"
            )
            current = connection.execute("SELECT value FROM meta WHERE key = 'version'").fetchone()
            version = int(current["value"]) if current is not None else SCHEMA_VERSION
            connection.execute(
                "INSERT INTO meta (key, value) VALUES ('version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (str(SCHEMA_VERSION),),
            )
            self._version = version

    @property
    def version(self) -> int:
        return self._version

    def _record(self, row: sqlite3.Row) -> ProjectRecord:
        return ProjectRecord(
            id=str(row["id"]),
            path=Path(str(row["path"])),
            name=str(row["name"]),
            last_opened=str(row["last_opened"]) if row["last_opened"] else None,
        )

    def list(self) -> tuple[ProjectRecord, ...]:
        """Все проекты: последний открытый — первым, затем по имени."""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM projects ORDER BY last_opened IS NULL, "
                "last_opened DESC, name COLLATE NOCASE"
            ).fetchall()
        return tuple(self._record(row) for row in rows)

    def get(self, project_id: str) -> ProjectRecord | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
        return None if row is None else self._record(row)

    def by_path(self, path: Path | str) -> ProjectRecord | None:
        canonical = str(Path(path).expanduser().resolve())
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM projects WHERE path = ?", (canonical,)
            ).fetchone()
        return None if row is None else self._record(row)

    def add(self, path: Path | str, *, name: str | None = None) -> ProjectRecord:
        """Добавить проект; повторный путь обновляет `last_opened`."""
        target = Path(path).expanduser().resolve()
        if not target.is_dir():
            raise ValueError(f"project directory does not exist: {target}")
        existing = self.by_path(target)
        stamp = _now()
        if existing is not None:
            with self._connect() as connection:
                connection.execute(
                    "UPDATE projects SET last_opened = ? WHERE id = ?", (stamp, existing.id)
                )
            return self.get(existing.id) or existing

        project_id = uuid4().hex
        data_dir = project_data_dir(project_id)
        data_dir.mkdir(parents=True, exist_ok=True)
        _bootstrap(data_dir, name or target.name or str(target))
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO projects (id, path, name, last_opened) VALUES (?, ?, ?, ?)",
                (project_id, str(target), (name or target.name or str(target)), stamp),
            )
        record = self.get(project_id)
        assert record is not None
        return record

    def touch(self, project_id: str) -> ProjectRecord | None:
        """Отметить открытие проекта (для сортировки списка)."""
        with self._connect() as connection:
            connection.execute(
                "UPDATE projects SET last_opened = ? WHERE id = ?", (_now(), project_id)
            )
        return self.get(project_id)

    def relink(self, project_id: str, path: Path | str) -> ProjectRecord:
        """Привязать известный проект к новой папке: данные остаются те же."""
        target = Path(path).expanduser().resolve()
        if not target.is_dir():
            raise ValueError(f"project directory does not exist: {target}")
        other = self.by_path(target)
        if other is not None and other.id != project_id:
            raise ValueError(f"directory is already linked to project {other.id!r}")
        record = self.get(project_id)
        if record is None:
            raise ValueError(f"unknown project: {project_id!r}")
        with self._connect() as connection:
            connection.execute(
                "UPDATE projects SET path = ?, last_opened = ? WHERE id = ?",
                (str(target), _now(), project_id),
            )
        updated = self.get(project_id)
        assert updated is not None
        return updated

    def remove(self, project_id: str, *, delete_data: bool = False) -> ProjectRecord:
        """Убрать проект из реестра; данные удаляются только по явному флагу."""
        record = self.get(project_id)
        if record is None:
            raise ValueError(f"unknown project: {project_id!r}")
        with self._connect() as connection:
            connection.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        if delete_data:
            shutil.rmtree(record.data_dir, ignore_errors=True)
        return record

    def settings(self) -> Mapping[str, str]:
        """Настройки приложения из `meta` (кроме версии)."""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT key, value FROM meta WHERE key != 'version' ORDER BY key"
            ).fetchall()
        return {str(row["key"]): str(row["value"]) for row in rows}

    def set_setting(self, key: str, value: str) -> None:
        if key == "version":
            raise ValueError("version is managed by migrations")
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


__all__ = [
    "REGISTRY_NAME",
    "SCHEMA_VERSION",
    "ProjectRecord",
    "ProjectRegistry",
    "cache_root",
    "config_root",
    "data_root",
    "project_data_dir",
    "registry_path",
]
