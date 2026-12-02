"""Реестр проектов и источников, каталоги состояния (ADR-0029, ADR-0046).

Данные приложения живут вне папки проекта: глобальный `registry.sqlite` и
`projects/<id>/` в XDG-каталоге. В самом проекте продукт ничего не создаёт,
поэтому архивы остаются чистыми. Перемещение папки лечится `relink`: `id`
не зависит от пути, данные не теряются.
"""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

#: Версия схемы реестра. Меняется вместе с миграцией.
SCHEMA_VERSION = 2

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


def source_cache_dir(source_id: str) -> Path:
    """Кэш индекса источника: `cache/sources/<id>`.

    Удаляем: цена — один полный проход индексатора, данные не теряются
    (ADR-0046 §3).
    """
    return cache_root() / "sources" / source_id


def make_id(name: str, *, stamp: datetime | None = None, token: str | None = None) -> str:
    """Технический id: `slug-YYYYMMDD-hex4` (ADR-0046 §2).

    Имя пользователя живёт отдельно: меняется свободно и на пути не влияет.
    """
    slug = re.sub(r"[^\w]+", "-", name.strip().lower())
    slug = re.sub(r"-{2,}", "-", slug).strip("-_")[:24].strip("-_") or "project"
    day = (stamp or datetime.now(UTC)).strftime("%Y%m%d")
    tail = token or uuid4().hex[:4]
    return f"{slug}-{day}-{tail}"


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
                "last_opened TEXT, imported_from TEXT, source_id TEXT)"
            )
            # Реестр v1 создавал projects без провенанса: добавляем колонки,
            # если база пришла из прошлой версии.
            columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(projects)").fetchall()
            }
            for column in ("imported_from", "source_id"):
                if column not in columns:
                    connection.execute(f"ALTER TABLE projects ADD COLUMN {column} TEXT")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS sources ("
                "id TEXT PRIMARY KEY, path TEXT NOT NULL UNIQUE, name TEXT NOT NULL, "
                "profile TEXT, template TEXT, last_scan TEXT, last_opened TEXT)"
            )
            source_columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(sources)").fetchall()
            }
            if "template" not in source_columns:
                connection.execute("ALTER TABLE sources ADD COLUMN template TEXT")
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


@dataclass(frozen=True, slots=True)
class SourceRecord:
    """Внешний источник (ADR-0046): папка, которую читаем, и её профиль."""

    id: str
    path: Path
    name: str
    profile: str | None
    template: str | None
    last_scan: str | None
    last_opened: str | None

    @property
    def exists(self) -> bool:
        """Папка источника на месте."""
        return self.path.is_dir()

    @property
    def cache_dir(self) -> Path:
        return source_cache_dir(self.id)


class SourceRegistry:
    """Реестр внешних источников в том же `registry.sqlite` (ADR-0046 §1)."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or registry_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        ProjectRegistry(self.path)  # миграция схемы — общая

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        return connection

    def _record(self, row: sqlite3.Row) -> SourceRecord:
        return SourceRecord(
            id=str(row["id"]),
            path=Path(str(row["path"])),
            name=str(row["name"]),
            profile=str(row["profile"]) if row["profile"] else None,
            template=str(row["template"]) if row["template"] else None,
            last_scan=str(row["last_scan"]) if row["last_scan"] else None,
            last_opened=str(row["last_opened"]) if row["last_opened"] else None,
        )

    def list(self) -> tuple[SourceRecord, ...]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM sources ORDER BY last_opened IS NULL, "
                "last_opened DESC, name COLLATE NOCASE"
            ).fetchall()
        return tuple(self._record(row) for row in rows)

    def get(self, source_id: str) -> SourceRecord | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
        return None if row is None else self._record(row)

    def by_path(self, path: Path | str) -> SourceRecord | None:
        canonical = str(Path(path).expanduser().resolve())
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM sources WHERE path = ?", (canonical,)
            ).fetchone()
        return None if row is None else self._record(row)

    def add(
        self,
        path: Path | str,
        *,
        name: str | None = None,
        profile: str | None = None,
        template: str | None = None,
    ) -> SourceRecord:
        """Добавить источник; повторный путь обновляет отметку открытия."""
        target = Path(path).expanduser().resolve()
        if not target.is_dir():
            raise ValueError(f"source directory does not exist: {target}")
        stamp = _now()
        existing = self.by_path(target)
        if existing is not None:
            with self._connect() as connection:
                connection.execute(
                    "UPDATE sources SET last_opened = ?, profile = COALESCE(?, profile), "
                    "template = COALESCE(?, template) WHERE id = ?",
                    (stamp, profile, template, existing.id),
                )
            return self.get(existing.id) or existing

        label = (name or target.name or str(target)).strip()
        source_id = make_id(label, stamp=datetime.now(UTC))
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO sources (id, path, name, profile, template, last_opened) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (source_id, str(target), label, profile, template, stamp),
            )
        record = self.get(source_id)
        assert record is not None
        return record

    def touch(self, source_id: str) -> SourceRecord | None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE sources SET last_opened = ? WHERE id = ?", (_now(), source_id)
            )
        return self.get(source_id)

    def mark_scan(self, source_id: str, *, stamp: str | None = None) -> SourceRecord | None:
        """Отметить успешный скан (для сортировки и «устарел ли кэш»)."""
        with self._connect() as connection:
            connection.execute(
                "UPDATE sources SET last_scan = ?, last_opened = ? WHERE id = ?",
                (stamp or _now(), _now(), source_id),
            )
        return self.get(source_id)

    def remove(self, source_id: str, *, delete_cache: bool = False) -> SourceRecord:
        record = self.get(source_id)
        if record is None:
            raise ValueError(f"unknown source: {source_id!r}")
        with self._connect() as connection:
            connection.execute("DELETE FROM sources WHERE id = ?", (source_id,))
        if delete_cache:
            shutil.rmtree(record.cache_dir, ignore_errors=True)
        return record


__all__ = [
    "REGISTRY_NAME",
    "SCHEMA_VERSION",
    "ProjectRecord",
    "ProjectRegistry",
    "SourceRecord",
    "SourceRegistry",
    "cache_root",
    "config_root",
    "data_root",
    "make_id",
    "project_data_dir",
    "registry_path",
    "source_cache_dir",
]
