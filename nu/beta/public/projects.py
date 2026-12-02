"""Реестр проектов и источников, каталоги состояния (ADR-0029, ADR-0046).

Данные приложения живут вне папки проекта: глобальный `registry.sqlite` и
`projects/<id>/` в XDG-каталоге. В самом проекте продукт ничего не создаёт,
поэтому архивы остаются чистыми. Перемещение папки лечится `relink`: `id`
не зависит от пути, данные не теряются.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from nu.psi.contracts.alpha import SourceProfile

#: Версия схемы реестра. Меняется вместе с миграцией.
SCHEMA_VERSION = 4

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
    """Запись реестра: проект, его папка-источник и каталог данных.

    `kind` различает внешний проект (данные рядом с архивом, ADR-0029 —
    legacy) и импортированный (данные внутри приложения, ADR-0046). Для
    импортированного `path` — это провенанс, а не рабочий каталог.
    """

    id: str
    path: Path | None
    name: str
    last_opened: str | None
    kind: str = "external"
    imported_from: str | None = None
    source_id: str | None = None

    @property
    def exists(self) -> bool:
        """Данные на месте: у внутреннего проекта — каталог, у внешнего — папка."""
        if self.kind == "internal":
            return self.data_dir.is_dir()
        return self.path is not None and self.path.is_dir()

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
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS projects ("
                "id TEXT PRIMARY KEY, path TEXT UNIQUE, name TEXT NOT NULL, "
                "last_opened TEXT, imported_from TEXT, source_id TEXT, "
                "kind TEXT NOT NULL DEFAULT 'external')"
            )
            # Реестр v1 создавал projects без провенанса: добавляем колонки,
            # если база пришла из прошлой версии.
            columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(projects)").fetchall()
            }
            for column in ("imported_from", "source_id", "kind"):
                if column not in columns:
                    connection.execute(f"ALTER TABLE projects ADD COLUMN {column} TEXT")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS sources ("
                "id TEXT PRIMARY KEY, path TEXT UNIQUE, name TEXT NOT NULL, "
                "profile TEXT, template TEXT, last_scan TEXT, last_opened TEXT)"
            )
            source_columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(sources)").fetchall()
            }
            if "template" not in source_columns:
                connection.execute("ALTER TABLE sources ADD COLUMN template TEXT")
            # v4: у внутреннего проекта нет папки-источника — path может быть
            # NULL (провенанс живёт в imported_from). SQLite не умеет снять
            # NOT NULL, поэтому таблица пересобирается.
            current = connection.execute("SELECT value FROM meta WHERE key = 'version'").fetchone()
            version = int(current["value"]) if current is not None else SCHEMA_VERSION
            if version < 4:
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS projects_v4 ("
                    "id TEXT PRIMARY KEY, path TEXT UNIQUE, name TEXT NOT NULL, "
                    "last_opened TEXT, imported_from TEXT, source_id TEXT, "
                    "kind TEXT NOT NULL DEFAULT 'external')"
                )
                connection.execute(
                    "INSERT OR REPLACE INTO projects_v4 "
                    "(id, path, name, last_opened, imported_from, source_id, kind) "
                    "SELECT id, path, name, last_opened, imported_from, source_id, kind "
                    "FROM projects"
                )
                connection.execute("DROP TABLE projects")
                connection.execute("ALTER TABLE projects_v4 RENAME TO projects")
            connection.execute(
                "INSERT INTO meta (key, value) VALUES ('version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (str(SCHEMA_VERSION),),
            )
            self._version = SCHEMA_VERSION

    @property
    def version(self) -> int:
        return self._version

    def _record(self, row: sqlite3.Row) -> ProjectRecord:
        return ProjectRecord(
            id=str(row["id"]),
            path=Path(str(row["path"])) if row["path"] else None,
            name=str(row["name"]),
            last_opened=str(row["last_opened"]) if row["last_opened"] else None,
            kind=str(row["kind"]) if row["kind"] else "external",
            imported_from=str(row["imported_from"]) if row["imported_from"] else None,
            source_id=str(row["source_id"]) if row["source_id"] else None,
        )

    def list(self) -> tuple[ProjectRecord, ...]:
        """Все проекты: последний открытый — первым, затем по имени."""
        with closing(self._connect()) as connection, connection:
            rows = connection.execute(
                "SELECT * FROM projects ORDER BY last_opened IS NULL, "
                "last_opened DESC, name COLLATE NOCASE"
            ).fetchall()
        return tuple(self._record(row) for row in rows)

    def get(self, project_id: str) -> ProjectRecord | None:
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT * FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
        return None if row is None else self._record(row)

    def by_path(self, path: Path | str) -> ProjectRecord | None:
        canonical = str(Path(path).expanduser().resolve())
        with closing(self._connect()) as connection, connection:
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
            with closing(self._connect()) as connection, connection:
                connection.execute(
                    "UPDATE projects SET last_opened = ? WHERE id = ?", (stamp, existing.id)
                )
            return self.get(existing.id) or existing

        project_id = uuid4().hex
        data_dir = project_data_dir(project_id)
        data_dir.mkdir(parents=True, exist_ok=True)
        _bootstrap(data_dir, name or target.name or str(target))
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "INSERT INTO projects (id, path, name, last_opened) VALUES (?, ?, ?, ?)",
                (project_id, str(target), (name or target.name or str(target)), stamp),
            )
        record = self.get(project_id)
        assert record is not None
        return record

    def touch(self, project_id: str) -> ProjectRecord | None:
        """Отметить открытие проекта (для сортировки списка)."""
        with closing(self._connect()) as connection, connection:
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
        with closing(self._connect()) as connection, connection:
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
        with closing(self._connect()) as connection, connection:
            connection.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        if delete_data:
            shutil.rmtree(record.data_dir, ignore_errors=True)
        return record

    def create_project(
        self,
        name: str,
        *,
        profile: SourceProfile | None = None,
        plugins: Mapping[str, Mapping[str, Any]] | None = None,
        template: str | None = None,
    ) -> ProjectRecord:
        """Создать пустой внутренний проект: данные в XDG, папки-источника нет."""
        from nu.beta.public.settings import ProjectSettings, ensure_layout, save_settings

        label = name.strip() or "project"
        project_id = make_id(label)
        data_dir = project_data_dir(project_id)
        ensure_layout(data_dir)
        save_settings(
            data_dir,
            ProjectSettings(
                name=label,
                mode="internal",
                profile=profile,
                plugins={key: dict(value) for key, value in (plugins or {}).items()},
                template=template,
            ),
        )
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "INSERT INTO projects (id, path, name, last_opened, kind) "
                "VALUES (?, NULL, ?, ?, 'internal')",
                (project_id, label, _now()),
            )
        record = self.get(project_id)
        assert record is not None
        return record

    def rename(self, project_id: str, name: str) -> tuple[ProjectRecord, str | None]:
        """Переименовать проект: id не меняется, имя — атрибут (ADR-0046 §2).

        Возвращает запись и предупреждение, если имя уже занято другим
        проектом: совпадение разрешено, но молчать о нём нельзя.
        """
        clean = name.strip()
        if not clean:
            raise ValueError("project name must not be empty")
        record = self.get(project_id)
        if record is None:
            raise ValueError(f"unknown project: {project_id!r}")
        clash = next(
            (item for item in self.list() if item.id != project_id and item.name == clean), None
        )
        from dataclasses import replace as dataclass_replace

        from nu.beta.public.settings import load_settings, save_settings, settings_path

        if settings_path(record.data_dir).is_file():
            save_settings(
                record.data_dir, dataclass_replace(load_settings(record.data_dir), name=clean)
            )
        with closing(self._connect()) as connection, connection:
            connection.execute("UPDATE projects SET name = ? WHERE id = ?", (clean, project_id))
        updated = self.get(project_id)
        assert updated is not None
        warning = f"имя {clean!r} уже занято проектом {clash.id}" if clash is not None else None
        return updated, warning

    def settings(self) -> Mapping[str, str]:
        """Настройки приложения из `meta` (кроме версии)."""
        with closing(self._connect()) as connection, connection:
            rows = connection.execute(
                "SELECT key, value FROM meta WHERE key != 'version' ORDER BY key"
            ).fetchall()
        return {str(row["key"]): str(row["value"]) for row in rows}

    def set_setting(self, key: str, value: str) -> None:
        if key == "version":
            raise ValueError("version is managed by migrations")
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )


def stored_counts(database: Path) -> dict[str, int]:
    """Сколько объектов каждого вида лежит в сторе источника (для отчёта)."""
    if not Path(database).is_file():
        return {}
    counts: dict[str, int] = {}
    with closing(sqlite3.connect(database)) as connection:
        rows = connection.execute("SELECT doc FROM entities WHERE deleted = 0").fetchall()
    for (raw,) in rows:
        try:
            kind = str(json.loads(raw).get("kind") or "?")
        except (TypeError, ValueError):
            kind = "?"
        counts[kind] = counts.get(kind, 0) + 1
    return counts


def import_source(
    registry: ProjectRegistry,
    source: SourceRecord,
    *,
    name: str | None = None,
) -> ProjectRecord:
    """Импортировать источник в новый внутренний проект (ADR-0046 §4).

    Копируется только модель: `vault.sqlite3` из кэша источника. `sync.json`
    не переносится — сравнивать больше не с чем, проект живёт сам. Папка
    источника только читается.
    """
    database = source.cache_dir / "vault.sqlite3"
    if not database.is_file():
        raise ValueError("source is not scanned yet: agoralar source scan " + source.id)

    needed = database.stat().st_size
    free = shutil.disk_usage(data_root()).free
    if needed + 8 * 1024 * 1024 > free:
        raise ValueError(
            f"not enough space: need ~{needed} bytes, free {free}; "
            "перенос без копии (move) пока не реализован"
        )

    from nu.beta.public.settings import ProjectSettings, ensure_layout, save_settings
    from nu.psi.contracts.iota import load_template

    label = (name or source.name).strip() or source.name
    project_id = make_id(label)
    data_dir = project_data_dir(project_id)
    ensure_layout(data_dir)

    settings = ProjectSettings(name=label, mode="internal")
    if source.template:
        template = load_template(source.template)
        settings = ProjectSettings(
            name=label,
            mode="internal",
            profile=template.profile,
            plugins={key: dict(value) for key, value in template.plugins.items()},
            template=template.name,
        )
    save_settings(data_dir, settings)
    shutil.copy2(database, data_dir / "vault.sqlite3")

    stamp = _now()
    with closing(registry._connect()) as connection, connection:  # noqa: SLF001
        connection.execute(
            "INSERT INTO projects (id, path, name, last_opened, imported_from, source_id, kind) "
            "VALUES (?, ?, ?, ?, ?, ?, 'internal')",
            (project_id, None, label, stamp, str(source.path), source.id),
        )
    record = registry.get(project_id)
    assert record is not None
    return record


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
        with closing(self._connect()) as connection, connection:
            rows = connection.execute(
                "SELECT * FROM sources ORDER BY last_opened IS NULL, "
                "last_opened DESC, name COLLATE NOCASE"
            ).fetchall()
        return tuple(self._record(row) for row in rows)

    def get(self, source_id: str) -> SourceRecord | None:
        with closing(self._connect()) as connection, connection:
            row = connection.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
        return None if row is None else self._record(row)

    def by_path(self, path: Path | str) -> SourceRecord | None:
        canonical = str(Path(path).expanduser().resolve())
        with closing(self._connect()) as connection, connection:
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
            with closing(self._connect()) as connection, connection:
                connection.execute(
                    "UPDATE sources SET last_opened = ?, profile = COALESCE(?, profile), "
                    "template = COALESCE(?, template) WHERE id = ?",
                    (stamp, profile, template, existing.id),
                )
            return self.get(existing.id) or existing

        label = (name or target.name or str(target)).strip()
        source_id = make_id(label, stamp=datetime.now(UTC))
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "INSERT INTO sources (id, path, name, profile, template, last_opened) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (source_id, str(target), label, profile, template, stamp),
            )
        record = self.get(source_id)
        assert record is not None
        return record

    def touch(self, source_id: str) -> SourceRecord | None:
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "UPDATE sources SET last_opened = ? WHERE id = ?", (_now(), source_id)
            )
        return self.get(source_id)

    def mark_scan(self, source_id: str, *, stamp: str | None = None) -> SourceRecord | None:
        """Отметить успешный скан (для сортировки и «устарел ли кэш»)."""
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "UPDATE sources SET last_scan = ?, last_opened = ? WHERE id = ?",
                (stamp or _now(), _now(), source_id),
            )
        return self.get(source_id)

    def remove(self, source_id: str, *, delete_cache: bool = False) -> SourceRecord:
        record = self.get(source_id)
        if record is None:
            raise ValueError(f"unknown source: {source_id!r}")
        with closing(self._connect()) as connection, connection:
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
    "import_source",
    "make_id",
    "project_data_dir",
    "registry_path",
    "source_cache_dir",
    "stored_counts",
]
