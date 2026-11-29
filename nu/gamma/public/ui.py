"""Выбор интерфейса: установленный `agoralar-ui`, каталог или fallback (S4+).

Пользователь не должен знать путь к статике. Пакет `agoralar-ui` объявляет
entry point `agoralar.ui`, который отдаёт описание (путь, версия, диапазон
API). Если пакет установлен и совместим — `agoralar serve` берёт его сам;
`--ui DIR` остаётся для своей сборки, `--ui builtin` форсирует fallback.

Совместимость проверяется якорем `requires_api` (ADR-0023 S3): расхождение —
внятная причина и fallback, а не пустой экран.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from importlib.metadata import EntryPoint, entry_points
from pathlib import Path
from typing import Any

from packaging.specifiers import InvalidSpecifier, SpecifierSet

from nu.gamma.public.api_contract import API_VERSION

#: Группа entry points, которой UI объявляет себя продукту.
UI_ENTRY_GROUP = "agoralar.ui"


@dataclass(frozen=True, slots=True)
class UIInfo:
    """Какой интерфейс выбран и почему."""

    source: str  # installed | directory | builtin | incompatible
    path: Path | None = None
    version: str | None = None
    reason: str | None = None

    @property
    def usable(self) -> bool:
        return self.path is not None and self.source in {"installed", "directory"}


def find_installed_ui(
    points: Iterable[EntryPoint] | None = None,
) -> UIInfo:
    """Найти установленный `agoralar-ui` и проверить совместимость с API."""
    candidates = list(points) if points is not None else list(entry_points(group=UI_ENTRY_GROUP))
    if not candidates:
        return UIInfo(source="builtin", reason="agoralar-ui не установлен")

    try:
        descriptor = candidates[0].load()()
    except Exception as error:  # noqa: BLE001 - плагин чужой, падать нельзя
        return UIInfo(source="incompatible", reason=f"agoralar-ui не загрузился: {error}")

    if not isinstance(descriptor, Mapping):
        return UIInfo(source="incompatible", reason="agoralar.ui вернул не описание UI")
    info: Mapping[str, Any] = descriptor
    raw_path = info.get("path")
    if not isinstance(raw_path, str) or not raw_path:
        return UIInfo(source="incompatible", reason="в описании UI нет path")
    path = Path(raw_path)
    if not (path / "index.html").is_file():
        return UIInfo(source="incompatible", reason=f"в {path} нет index.html")

    version = info.get("version")
    version_text = str(version) if version is not None else None
    raw_range = info.get("requires_api")
    if not isinstance(raw_range, str) or not raw_range.strip():
        return UIInfo(
            source="incompatible",
            version=version_text,
            reason="UI не объявил requires_api",
        )
    try:
        compatible = SpecifierSet(raw_range).contains(API_VERSION)
    except InvalidSpecifier:
        return UIInfo(
            source="incompatible",
            version=version_text,
            reason=f"UI объявил неверный диапазон API {raw_range!r}",
        )
    if not compatible:
        return UIInfo(
            source="incompatible",
            version=version_text,
            reason=f"UI требует API {raw_range}, продукт отдаёт v{API_VERSION}",
        )
    return UIInfo(source="installed", path=path, version=version_text)


def resolve_ui(explicit: str | None = None) -> UIInfo:
    """Выбрать UI: явный каталог/`builtin` или установленный пакет."""
    if explicit == "builtin":
        return UIInfo(source="builtin", reason="выбран явно: --ui builtin")
    if explicit is not None:
        return UIInfo(source="directory", path=Path(explicit).expanduser())
    return find_installed_ui()


def describe_ui(info: UIInfo) -> str:
    """Строка для лога и `/api/v1/status`: что именно отдаётся."""
    if info.source == "installed":
        return f"installed agoralar-ui {info.version} ({info.path})"
    if info.source == "directory":
        return f"directory ({info.path})"
    if info.source == "incompatible":
        version = f" {info.version}" if info.version else ""
        return f"fallback builtin: agoralar-ui{version} несовместим ({info.reason})"
    return "builtin (deprecated fallback)"


__all__ = ["UI_ENTRY_GROUP", "UIInfo", "describe_ui", "find_installed_ui", "resolve_ui"]
