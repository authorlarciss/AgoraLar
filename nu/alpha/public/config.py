"""Конфиг продукта: DTO (ADR-0011, P4 плана).

Конфиг знает только то, что нужно продукту, чтобы собрать ядро с нужным
хранилищем: активный бэкенд, путь к данным и параметры плагинов. Модель
данных конфиг не описывает — она в схеме хранилища (ядро).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nu.alpha.public.profiles import SourceProfile

#: Имя встроенного бэкенда ядра (без плагинов): эталон для тестов и демо.
BUILTIN_STORE = "memory"

#: Режим проекта (ADR-0034): просмотр без правок или полноценная работа.
MODES = ("viewer", "internal")
VIEWER = "viewer"
DEFAULT_MODE = "internal"

#: Бэкенд по умолчанию для продукта. SQLite, а не json: инкрементальная
#: запись, индексы по фасетам и ссылкам, открытие на порядок быстрее
#: (замеры в `scripts/bench.py`). `json` остаётся в комплекте — он удобен для
#: переносимого файла, но архив по умолчанию живёт в sqlite.
DEFAULT_STORE = "sqlite"


@dataclass(frozen=True, slots=True)
class Config:
    """Настройки продукта."""

    store: str = DEFAULT_STORE
    #: `viewer` — анализ без правок модели, `internal` — можно править.
    mode: str = DEFAULT_MODE
    data: Path | None = None
    plugins: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    #: Автосинхронизация (5.6): `source`, `interval` (сек, 0 — только при
    #: открытии), `on_open` (bool). Живёт отдельно от `[plugins.*]`, потому что
    #: это политика продукта, а не параметры плагина.
    sync: Mapping[str, Any] = field(default_factory=dict)
    #: Профиль источника (ADR-0039): правила разбора дерева. Живёт в
    #: настройках проекта, а не в архиве; `None` — плагин решает сам.
    profile: SourceProfile | None = None

    def options_for(self, store: str) -> dict[str, Any]:
        """Параметры бэкенда: секция плагина + путь к данным.

        `data` — общий путь для файловых бэкендов; конкретная секция
        плагина его перекрывает.
        """
        options: dict[str, Any] = dict(self.plugins.get(store, {}))
        if self.data is not None and store != BUILTIN_STORE:
            options.setdefault("path", str(self.data))
        return options

    @property
    def sync_source(self) -> str | None:
        """Имя источника для автосинхронизации, если задано."""
        value = self.sync.get("source")
        return str(value) if isinstance(value, str) and value else None

    @property
    def sync_interval(self) -> int:
        """Период автосинхронизации в секундах; 0 — только при открытии."""
        value = self.sync.get("interval", 0)
        return int(value) if isinstance(value, int) and value > 0 else 0

    @property
    def sync_on_open(self) -> bool:
        value = self.sync.get("on_open", True)
        return bool(value)

    def plugin_options_for(self, name: str) -> dict[str, Any]:
        """Параметры плагина: только его секция, без `data`.

        `data` — путь хранилища, а не источника/анализатора; подставлять
        его в чужие настройки значило бы угадывать. Плагин получает ровно
        то, что записано в `[plugins.<name>]`.
        """
        return dict(self.plugins.get(name, {}))

    def source_options_for(self, source: str) -> dict[str, Any]:
        """То же, что `plugin_options_for` (имя сохранено ради совместимости)."""
        return self.plugin_options_for(source)


__all__ = ["BUILTIN_STORE", "Config"]
