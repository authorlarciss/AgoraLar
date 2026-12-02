"""Профиль источника: разбор и рендер TOML-таблицы (ADR-0038, ADR-0039).

Профиль живёт в настройках проекта, а не в архиве. Поэтому здесь только
чистые функции над `Mapping`: откуда взялась таблица (project.toml в данных
приложения, встроенный шаблон, файл, переданный руками) — не дело формата.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from nu.psi.contracts.alpha import (
    PROFILE_TABLE as PROFILE_TABLE,
)
from nu.psi.contracts.alpha import (
    PROFILE_VERSION as PROFILE_VERSION,
)
from nu.psi.contracts.alpha import (
    DepthLevel,
    ExtraLevel,
    SourceProfile,
    ZoneProfile,
)

#: Поля профиля. Неизвестное поле — ошибка, а не тихий пропуск: опечатка в
#: профиле иначе выглядит как «правило не сработало».
FIELDS = frozenset(
    {
        "version",
        "name",
        "source",
        "default_kind",
        "exclude",
        "depth",
        "kind_by_suffix",
        "tags_axis",
        "links_axis",
        "strip_codes",
        "text_axes",
        "zone",
        "code_axes",
        "code_axis",
    }
)


class ProfileError(ValueError):
    """Профиль повреждён или содержит недопустимые значения."""


def _string(data: Mapping[str, Any], key: str, *, origin: str, default: str | None = None) -> str:
    value = data.get(key, default)
    if not isinstance(value, str) or not value.strip():
        raise ProfileError(f"{origin}: поле {key!r} должно быть непустой строкой")
    return value


def _optional_string(data: Mapping[str, Any], key: str, *, origin: str) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ProfileError(f"{origin}: поле {key!r} должно быть непустой строкой или отсутствовать")
    return value


def _flag(data: Mapping[str, Any], key: str, *, origin: str, default: bool = True) -> bool:
    value = data.get(key, default)
    if not isinstance(value, bool):
        raise ProfileError(f"{origin}: поле {key!r} должно быть true или false")
    return value


def _string_list(data: Mapping[str, Any], key: str, *, origin: str) -> tuple[str, ...]:
    value = data.get(key, ())
    if not isinstance(value, (list, tuple)):
        raise ProfileError(f"{origin}: поле {key!r} должно быть массивом строк")
    items: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ProfileError(f"{origin}: в {key!r} допускаются только непустые строки")
        items.append(item)
    return tuple(items)


def _depth_levels(data: Mapping[str, Any], *, origin: str) -> tuple[DepthLevel, ...]:
    raw = data.get("depth", ())
    if not isinstance(raw, (list, tuple)):
        raise ProfileError(f"{origin}: поле 'depth' должно быть массивом таблиц")
    levels: list[DepthLevel] = []
    for index, item in enumerate(raw):
        if isinstance(item, str):
            levels.append(DepthLevel(axis=_require_name(item, origin, f"depth[{index}]")))
            continue
        if not isinstance(item, Mapping):
            raise ProfileError(f"{origin}: depth[{index}] должен быть таблицей или строкой")
        axis = _require_name(item.get("axis"), origin, f"depth[{index}].axis")
        glob = item.get("glob", "*")
        if not isinstance(glob, str) or not glob.strip():
            raise ProfileError(f"{origin}: depth[{index}].glob должен быть непустой строкой")
        levels.append(DepthLevel(axis=axis, glob=glob))
    return tuple(levels)


def _require_name(value: Any, origin: str, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ProfileError(f"{origin}: {field} должен быть непустой строкой")
    return value


def _kind_map(data: Mapping[str, Any], *, origin: str) -> Mapping[str, str]:
    raw = data.get("kind_by_suffix", {})
    if not isinstance(raw, Mapping):
        raise ProfileError(f"{origin}: поле 'kind_by_suffix' должно быть таблицей")
    result: dict[str, str] = {}
    for suffix, kind in raw.items():
        if not isinstance(suffix, str) or not suffix.startswith("."):
            raise ProfileError(
                f"{origin}: ключ kind_by_suffix {suffix!r} должен начинаться с точки"
            )
        result[suffix.lower()] = _require_name(kind, origin, f"kind_by_suffix[{suffix!r}]")
    return result


def parse_profile(data: Mapping[str, Any], *, origin: str = "профиль") -> SourceProfile:
    """Собрать профиль из таблицы (например, `[source_profile]` в project.toml)."""
    if not isinstance(data, Mapping):  # pragma: no cover - защита от вызывающего кода
        raise ProfileError(f"{origin}: профиль должен быть таблицей")
    unknown = sorted(set(data) - FIELDS)
    if unknown:
        raise ProfileError(f"{origin}: неизвестные поля профиля: {', '.join(unknown)}")
    version = data.get("version", PROFILE_VERSION)
    if version not in {1, PROFILE_VERSION}:
        raise ProfileError(
            f"{origin}: версия профиля {version!r} не поддерживается "
            f"(поддерживаются 1 и {PROFILE_VERSION})"
        )
    default_kind = data.get("default_kind", "object")
    if not isinstance(default_kind, str) or not default_kind.strip():
        raise ProfileError(f"{origin}: поле 'default_kind' должно быть непустой строкой")
    return SourceProfile(
        name=_string(data, "name", origin=origin),
        source=_string(data, "source", origin=origin),
        default_kind=default_kind,
        exclude=_string_list(data, "exclude", origin=origin),
        depth=_depth_levels(data, origin=origin),
        kind_by_suffix=_kind_map(data, origin=origin),
        tags_axis=_optional_string(data, "tags_axis", origin=origin),
        links_axis=_optional_string(data, "links_axis", origin=origin),
        strip_codes=_flag(data, "strip_codes", origin=origin),
        text_axes=_flag(data, "text_axes", origin=origin, default=False),
        zones=_zones(data.get("zone", ()), origin=origin),
        code_axes=_code_axes(data.get("code_axes", {}), origin=origin),
        code_axis=_optional_string(data, "code_axis", origin=origin),
    )


def _code_axes(raw: object, *, origin: str) -> Mapping[str, Mapping[str, str]]:
    if not isinstance(raw, Mapping):
        raise ProfileError(f"{origin}: поле 'code_axes' должно быть таблицей")
    result: dict[str, Mapping[str, str]] = {}
    for code, mapping in raw.items():
        if not isinstance(code, str) or not code.strip():
            raise ProfileError(f"{origin}: код в code_axes должен быть непустой строкой")
        if not isinstance(mapping, Mapping) or not mapping:
            raise ProfileError(f"{origin}: code_axes[{code!r}] должен быть непустой таблицей")
        values: dict[str, str] = {}
        for axis, value in mapping.items():
            values[_require_name(axis, origin, f"code_axes[{code!r}]")] = _require_name(
                value, origin, f"code_axes[{code!r}][{axis!r}]"
            )
        result[code] = values
    return result


def _zones(raw: object, *, origin: str) -> tuple[ZoneProfile, ...]:
    if not isinstance(raw, (list, tuple)):
        raise ProfileError(f"{origin}: поле 'zone' должно быть массивом таблиц")
    zones: list[ZoneProfile] = []
    for index, item in enumerate(raw):
        where = f"zone[{index}]"
        if not isinstance(item, Mapping):
            raise ProfileError(f"{origin}: {where} должен быть таблицей")
        unknown = sorted(set(item) - {"match", "depth", "exclude", "kind", "strip_codes", "extra"})
        if unknown:
            raise ProfileError(f"{origin}: {where}: неизвестные поля: {', '.join(unknown)}")
        matches = _matches(item.get("match"), origin=origin, where=where)
        kind = item.get("kind")
        if kind is not None:
            kind = _require_name(kind, origin, f"{where}.kind")
        strip = item.get("strip_codes")
        if strip is not None and not isinstance(strip, bool):
            raise ProfileError(f"{origin}: {where}.strip_codes должен быть true или false")
        zones.append(
            ZoneProfile(
                matches=matches,
                depth=_depth_levels(item, origin=origin),
                exclude=_string_list(item, "exclude", origin=origin),
                kind=kind,
                strip_codes=strip,
                extra=_extra(item.get("extra"), origin=origin, where=where),
            )
        )
    return tuple(zones)


def _matches(raw: object, *, origin: str, where: str) -> tuple[str, ...]:
    if isinstance(raw, str):
        if not raw.strip():
            raise ProfileError(f"{origin}: {where}.match должен быть непустой строкой")
        return (raw,)
    if isinstance(raw, (list, tuple)):
        values = tuple(item for item in raw if isinstance(item, str) and item.strip())
        if len(values) != len(raw) or not values:
            raise ProfileError(f"{origin}: {where}.match должен быть строкой или массивом строк")
        return values
    raise ProfileError(f"{origin}: {where}.match должен быть строкой или массивом строк")


def _extra(raw: object, *, origin: str, where: str = "extra") -> ExtraLevel | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise ProfileError(f"{origin}: {where}.extra должен быть таблицей")
    axis = _require_name(raw.get("axis"), origin, f"{where}.extra.axis")
    offset = raw.get("offset", 0)
    if not isinstance(offset, int) or offset < 0:
        raise ProfileError(f"{origin}: {where}.extra.offset должен быть целым >= 0")
    return ExtraLevel(axis=axis, offset=offset)


def _depth_block(table: str, level: DepthLevel) -> list[str]:
    block = ["", f"[[{table}.depth]]", f"axis = {_quote(level.axis)}"]
    if level.glob != "*":
        block.append(f"glob = {_quote(level.glob)}")
    return block


def _zone_block(table: str, zone: ZoneProfile) -> list[str]:
    match = (
        _quote(zone.matches[0])
        if len(zone.matches) == 1
        else "[" + ", ".join(_quote(item) for item in zone.matches) + "]"
    )
    block = ["", f"[[{table}.zone]]", f"match = {match}"]
    if zone.kind is not None:
        block.append(f"kind = {_quote(zone.kind)}")
    if zone.strip_codes is not None:
        block.append(f"strip_codes = {'true' if zone.strip_codes else 'false'}")
    if zone.exclude:
        items = ", ".join(_quote(item) for item in zone.exclude)
        block.append(f"exclude = [{items}]")
    if zone.extra is not None:
        block.append("")
        block.append(f"[{table}.zone.extra]")
        block.append(f"axis = {_quote(zone.extra.axis)}")
        if zone.extra.offset:
            block.append(f"offset = {zone.extra.offset}")
    for level in zone.depth:
        block.extend(_depth_block(f"{table}.zone", level))
    return block


def _quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def render_profile(profile: SourceProfile, *, table: str = PROFILE_TABLE) -> str:
    """Отрендерить профиль обратно в TOML-таблицу (для записи в project.toml)."""
    lines = [
        f"[{table}]",
        f"version = {PROFILE_VERSION}",
        f"name = {_quote(profile.name)}",
        f"source = {_quote(profile.source)}",
        f"default_kind = {_quote(profile.default_kind)}",
    ]
    if profile.exclude:
        items = ", ".join(_quote(item) for item in profile.exclude)
        lines.append(f"exclude = [{items}]")
    if profile.tags_axis is not None:
        lines.append(f"tags_axis = {_quote(profile.tags_axis)}")
    if profile.links_axis is not None:
        lines.append(f"links_axis = {_quote(profile.links_axis)}")
    if not profile.strip_codes:
        lines.append("strip_codes = false")
    if profile.text_axes:
        lines.append("text_axes = true")
    if profile.code_axis is not None:
        lines.append(f"code_axis = {_quote(profile.code_axis)}")
    if profile.code_axes:
        lines.extend(("", f"[{table}.code_axes]"))
        for code, mapping in sorted(profile.code_axes.items()):
            pairs = ", ".join(f"{key} = {_quote(value)}" for key, value in sorted(mapping.items()))
            lines.append(f"{_quote(code)} = {{ {pairs} }}")
    if profile.kind_by_suffix:
        lines.extend(("", f"[{table}.kind_by_suffix]"))
        lines.extend(
            f"{_quote(suffix)} = {_quote(kind)}"
            for suffix, kind in sorted(profile.kind_by_suffix.items())
        )
    for level in profile.depth:
        lines.extend(_depth_block(table, level))
    for zone in profile.zones:
        lines.extend(_zone_block(table, zone))
    return "\n".join(lines) + "\n"
