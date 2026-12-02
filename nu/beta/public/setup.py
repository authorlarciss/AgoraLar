"""Мастер первого проекта: состояние, превью и применение шаблона (5.5).

Работает только с папкой, которую обслуживает сервер: её выбрал человек
(CLI `open`/`serve` или мост оболочки), а не HTTP-клиент — так путь никогда не
приходит из браузера (ADR-0020). Мастер не изобретает новый смысл, а
показывает то же, что `init --template`, экранами (5.1).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from axislar_core.contracts import AxisDefinition, DomainError, IStorageEngine, ScalarDefinition

from nu.beta.public.project import CONFIG_NAME
from nu.psi.contracts.iota import Template, available_templates, load_template

#: Имя файла конфига проекта.
CONFIG_FILE = CONFIG_NAME


@dataclass(frozen=True, slots=True)
class TemplateCard:
    """Шаблон для списка выбора."""

    name: str
    summary: str
    store: str
    profile: str | None = None


@dataclass(frozen=True, slots=True)
class SetupPreview:
    """Что изменится, если применить шаблон: без записи."""

    base: str
    config_exists: bool
    template: str
    axes_to_add: tuple[str, ...]
    scalars_to_add: tuple[str, ...]
    plugins: dict[str, dict[str, Any]]
    profile: str | None = None


def setup_state(
    base: Path, *, settings_dir: Path | None = None
) -> tuple[bool, tuple[TemplateCard, ...]]:
    """Нужен ли мастер и какие шаблоны есть."""
    exists = _settings_file(base, settings_dir).is_file()
    cards = tuple(
        TemplateCard(
            name=item.name,
            summary=item.summary,
            store=item.store,
            profile=item.profile.name if item.profile else None,
        )
        for item in available_templates()
    )
    return exists, cards


def _settings_file(base: Path, settings_dir: Path | None) -> Path:
    """Где живут настройки: `project.toml` в данных проекта или legacy-конфиг."""
    if settings_dir is not None:
        from nu.beta.public.settings import settings_path

        return settings_path(Path(settings_dir))
    return Path(base) / CONFIG_FILE


def _missing(
    schema_axes: tuple[str, ...], schema_scalars: tuple[str, ...], template: Template
) -> tuple[tuple[AxisDefinition, ...], tuple[ScalarDefinition, ...]]:
    axes = tuple(item for item in template.axes if item.name not in schema_axes)
    scalars = tuple(item for item in template.scalars if item.name not in schema_scalars)
    return axes, scalars


async def preview_setup(
    base: Path,
    template_name: str,
    engine: IStorageEngine,
    *,
    settings_dir: Path | None = None,
) -> SetupPreview:
    """Показать, что будет добавлено; ничего не пишет."""
    template = load_template(template_name)
    schema = await engine.get_schema()
    axes, scalars = _missing(
        tuple(item.name for item in schema.axes),
        tuple(item.name for item in schema.scalars),
        template,
    )
    return SetupPreview(
        base=str(Path(base)),
        config_exists=_settings_file(base, settings_dir).is_file(),
        template=template.name,
        axes_to_add=tuple(item.name for item in axes),
        scalars_to_add=tuple(item.name for item in scalars),
        plugins={name: dict(options) for name, options in template.plugins.items()},
        profile=template.profile.name if template.profile else None,
    )


async def apply_setup(
    base: Path,
    template_name: str,
    engine: IStorageEngine,
    *,
    settings_dir: Path | None = None,
) -> tuple[SetupPreview, tuple[DomainError, ...]]:
    """Добавить оси/скаляры шаблона и записать настройки проекта.

    Настройки пишутся в `projects/<id>/project.toml` (ADR-0029 §3,
    ADR-0046 §7): в папке-источнике не появляется ничего. `settings_dir`
    без значения — legacy-путь `--data`/демо, где конфиг лежит рядом.
    """
    template = load_template(template_name)
    target = Path(base)
    preview_data = await preview_setup(target, template_name, engine, settings_dir=settings_dir)

    errors: list[DomainError] = []
    schema = await engine.get_schema()
    for axis in template.axes:
        if schema.axis(axis.name) is not None:
            continue
        found = await engine.add_axis(axis)
        errors.extend(found)
    for scalar in template.scalars:
        if schema.scalar(scalar.name) is not None:
            continue
        found = await engine.add_scalar(scalar)
        errors.extend(found)

    config = _settings_file(target, settings_dir)
    if not config.is_file():
        if settings_dir is not None:
            from nu.beta.public.settings import ProjectSettings, save_settings

            save_settings(
                Path(settings_dir),
                ProjectSettings(
                    name=target.name or None,
                    mode="internal",
                    profile=template.profile,
                    plugins={key: dict(value) for key, value in template.plugins.items()},
                    template=template.name,
                ),
            )
        else:
            from nu.psi.contracts.alpha import Config
            from nu.psi.contracts.iota import save_config

            target.mkdir(parents=True, exist_ok=True)
            save_config(
                Config(
                    store=template.store,
                    plugins=dict(template.plugins),
                    profile=template.profile,
                ),
                config,
            )
    return preview_data, tuple(errors)


__all__ = [
    "CONFIG_FILE",
    "SetupPreview",
    "TemplateCard",
    "apply_setup",
    "preview_setup",
    "setup_state",
]
