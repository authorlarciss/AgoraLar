"""Настройки проекта в данных приложения (ADR-0035 §2, ADR-0039).

`projects/<id>/project.toml` — дом профиля источника и режима проекта. Файл
живёт вне архива: источник не загрязняется, а проект переносится вместе со
своими данными (ADR-0029). Источник истины — этот файл; архив остаётся
входом.

Структура каталога проекта (создаётся по требованию):

    project.toml
    index.sqlite3
    notes/            — заметки как обычные .md (vault Obsidian)
    media/blobs/      — медиа по хэшу
    artifacts/        — производные артефакты
    views/            — симлинк-зеркала представлений (только чтение)
    trash/            — удалённое, с возможностью вернуть
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from nu.psi.contracts.alpha import (
    DEFAULT_MODE,
    MODES,
    PROFILE_TABLE,
    Config,
    SourceProfile,
)
from nu.psi.contracts.iota import ProfileError, parse_profile, render_profile

#: Имя файла настроек проекта внутри каталога данных.
SETTINGS_NAME = "project.toml"

#: Подкаталоги проекта, которые создаются при инициализации хранилища.
LAYOUT = ("notes", "media/blobs", "artifacts", "views", "trash")


class SettingsError(ValueError):
    """project.toml повреждён или содержит недопустимое значение."""


@dataclass(frozen=True, slots=True)
class ProjectSettings:
    """Настройки проекта: режим, профиль источника и параметры плагинов."""

    name: str | None = None
    mode: str = DEFAULT_MODE
    profile: SourceProfile | None = None
    plugins: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    #: Декларативные шаблоны объектов (ADR-0037): имя → спецификация формы.
    templates: Mapping[str, Any] = field(default_factory=dict)
    #: Шаблон, из которого создан проект: по нему чинится недостающая схема
    #: (скаляры `title`, оси `path`/`filename`) при синхронизации (ADR-0046).
    template: str | None = None

    def as_config(self, *, store: str, data: Path) -> Config:
        """Собрать `Config` продукта из настроек проекта."""
        return Config(
            store=store,
            mode=self.mode,
            data=data,
            plugins={name: dict(section) for name, section in self.plugins.items()},
            profile=self.profile,
        )


def settings_path(data_dir: Path) -> Path:
    return Path(data_dir) / SETTINGS_NAME


def load_settings(data_dir: Path) -> ProjectSettings:
    """Прочитать настройки; отсутствие файла — настройки по умолчанию."""
    path = settings_path(data_dir)
    if not path.is_file():
        return ProjectSettings()
    return parse_settings(path.read_text(encoding="utf-8"), source=path)


def parse_settings(text: str, *, source: Path | None = None) -> ProjectSettings:
    """Разобрать TOML настроек проекта."""
    where = f"project {source}" if source else "project settings"
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise SettingsError(f"{where}: broken toml: {error}") from error

    section = raw.get("project", {})
    if not isinstance(section, dict):
        raise SettingsError(f"{where}: [project] must be a table")
    name = section.get("name")
    if name is not None and (not isinstance(name, str) or not name.strip()):
        raise SettingsError(f"{where}: project.name must be a non-empty string")
    template = section.get("template")
    if template is not None and (not isinstance(template, str) or not template.strip()):
        raise SettingsError(f"{where}: project.template must be a non-empty string")
    mode = section.get("mode", DEFAULT_MODE)
    if mode not in MODES:
        raise SettingsError(f"{where}: project.mode must be one of {', '.join(MODES)}")

    profile = None
    raw_profile = raw.get(PROFILE_TABLE)
    if raw_profile is not None:
        if not isinstance(raw_profile, dict):
            raise SettingsError(f"{where}: {PROFILE_TABLE!r} must be a table")
        try:
            profile = parse_profile(raw_profile, origin=where)
        except ProfileError as error:
            raise SettingsError(str(error)) from error

    plugins: dict[str, Mapping[str, Any]] = {}
    raw_plugins = raw.get("plugins", {})
    if not isinstance(raw_plugins, dict):
        raise SettingsError(f"{where}: [plugins] must be a table")
    for plugin, options in raw_plugins.items():
        if not isinstance(options, dict):
            raise SettingsError(f"{where}: plugins.{plugin} must be a table")
        plugins[str(plugin)] = options

    templates = _templates(raw.get("templates", {}), where=where)
    return ProjectSettings(
        name=name,
        mode=mode,
        profile=profile,
        plugins=plugins,
        templates=templates,
        template=str(template) if template else None,
    )


def _templates(raw: object, *, where: str) -> dict[str, Any]:
    """Разобрать `[templates.<имя>]`: вид, заголовок, секции и поля."""
    if not isinstance(raw, dict):
        raise SettingsError(f"{where}: [templates] must be a table")
    from nu.beta.public.forms import FieldSpec, TemplateSpec

    result: dict[str, TemplateSpec] = {}
    for name, section in raw.items():
        if not isinstance(section, dict):
            raise SettingsError(f"{where}: templates.{name} must be a table")
        fields = []
        raw_fields = section.get("field") or section.get("fields") or []
        if not isinstance(raw_fields, list):
            raise SettingsError(f"{where}: templates.{name}.field must be an array")
        for item in raw_fields:
            if not isinstance(item, dict) or "axis" not in item:
                raise SettingsError(f"{where}: templates.{name}.fields item needs 'axis'")
            fields.append(
                FieldSpec(
                    name=str(item["axis"]),
                    kind=str(item.get("kind", "categorical")),
                    required=bool(item.get("required", False)),
                    multi=bool(item.get("multi", False)),
                    options=tuple(str(value) for value in item.get("options", ())),
                    depends_on=item.get("depends_on"),
                    when=tuple(str(value) for value in item.get("when", ())),
                )
            )
        result[str(name)] = TemplateSpec(
            name=str(name),
            kind=str(section.get("kind", "note")),
            fields=tuple(fields),
            title=section.get("title"),
            sections=tuple(str(item) for item in section.get("sections", ())),
        )
    return result


def render_settings(settings: ProjectSettings) -> str:
    """Сериализовать настройки в TOML."""
    lines = ["[project]"]
    if settings.name:
        lines.append(f'name = "{settings.name}"')
    lines.append(f'mode = "{settings.mode}"')
    if settings.template:
        lines.append(f'template = "{settings.template}"')
    if settings.profile is not None:
        lines.append("")
        lines.append(render_profile(settings.profile).rstrip("\n"))
    for plugin, options in sorted(settings.plugins.items()):
        lines.append("")
        lines.append(f"[plugins.{plugin}]")
        for key, value in sorted(options.items()):
            lines.append(f"{key} = {_value(value)}")
    return "\n".join(lines) + "\n"


def save_settings(data_dir: Path, settings: ProjectSettings) -> Path:
    """Записать настройки атомарно (через временный файл)."""
    path = settings_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".toml.tmp")
    temporary.write_text(render_settings(settings), encoding="utf-8")
    temporary.replace(path)
    return path


def ensure_layout(data_dir: Path) -> tuple[Path, ...]:
    """Создать структуру каталога проекта; вернуть созданные каталоги."""
    created: list[Path] = []
    for relative in LAYOUT:
        directory = Path(data_dir) / relative
        if not directory.is_dir():
            directory.mkdir(parents=True, exist_ok=True)
            created.append(directory)
    return tuple(created)


def with_mode(settings: ProjectSettings, mode: str) -> ProjectSettings:
    if mode not in MODES:
        raise SettingsError(f"project.mode must be one of {', '.join(MODES)}")
    return replace(settings, mode=mode)


def _value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, tuple)):
        inner = ", ".join(_value(item) for item in value)
        return f"[{inner}]"
    return f'"{value}"'
