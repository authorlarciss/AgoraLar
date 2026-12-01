"""Шаблоны как данные и генератор форм (ADR-0037).

Шаблон описывает поля объекта: какие оси обязательны, какие значения
допустимы и от чего поле зависит. Форма строится из схемы: продукт генерирует
её сам, человек может переопределить, а плагин-рендер только рисует. Никаких
доменных условий в коде — `depends_on`/`when` это данные.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime

from axislar_core.contracts import AxisKind, StorageSchema


@dataclass(frozen=True, slots=True)
class FieldSpec:
    """Одно поле формы: ось, её тип и правила."""

    name: str
    kind: str
    required: bool = False
    multi: bool = False
    options: tuple[str, ...] = ()
    depends_on: str | None = None
    when: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        data: dict[str, object] = {
            "name": self.name,
            "kind": self.kind,
            "required": self.required,
            "multi": self.multi,
        }
        if self.options:
            data["options"] = list(self.options)
        if self.depends_on:
            data["depends_on"] = self.depends_on
        if self.when:
            data["when"] = list(self.when)
        return data


@dataclass(frozen=True, slots=True)
class TemplateSpec:
    """Шаблон объекта: вид и поля, которые он показывает."""

    name: str
    kind: str = "note"
    fields: tuple[FieldSpec, ...] = ()
    title: str | None = None
    description: str | None = None
    #: Секции тела заметки в порядке вывода (данные, не код).
    sections: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "kind": self.kind,
            "title": self.title or self.name,
            "description": self.description,
            "fields": [item.as_dict() for item in self.fields],
        }


@dataclass(frozen=True, slots=True)
class FormValues:
    """Проверенные значения формы, готовые к записи в фасеты."""

    facets: Mapping[str, tuple[object, ...]] = field(default_factory=dict)
    errors: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.errors


def generate_template(
    schema: StorageSchema,
    *,
    name: str = "object",
    kind: str = "note",
    required: Iterable[str] = (),
    depends: Mapping[str, tuple[str, tuple[str, ...]]] | None = None,
) -> TemplateSpec:
    """Сгенерировать шаблон из схемы: все оси, плюс правила по данным."""
    required_set = set(required)
    rules = dict(depends or {})
    fields: list[FieldSpec] = []
    for axis in schema.axes:
        dependency = rules.get(axis.name)
        fields.append(
            FieldSpec(
                name=axis.name,
                kind=axis.kind.value,
                required=axis.name in required_set,
                multi=axis.multi,
                options=tuple(axis.values),
                depends_on=dependency[0] if dependency else None,
                when=tuple(dependency[1]) if dependency else (),
            )
        )
    return TemplateSpec(name=name, kind=kind, fields=tuple(fields))


def visible_fields(template: TemplateSpec, values: Mapping[str, object]) -> tuple[FieldSpec, ...]:
    """Поля, которые видны при текущих значениях (`depends_on` + `when`)."""
    visible: list[FieldSpec] = []
    for spec in template.fields:
        if spec.depends_on is None:
            visible.append(spec)
            continue
        current = values.get(spec.depends_on)
        current_values = (
            [str(item) for item in current]
            if isinstance(current, (list, tuple))
            else [str(current)]
            if current is not None
            else []
        )
        if not spec.when or any(item in spec.when for item in current_values):
            visible.append(spec)
    return tuple(visible)


def validate_values(template: TemplateSpec, values: Mapping[str, object]) -> FormValues:
    """Проверить значения против шаблона: обязательность, словарь, типы."""
    errors: list[str] = []
    facets: dict[str, tuple[object, ...]] = {}
    for spec in visible_fields(template, values):
        raw = values.get(spec.name)
        items = _items(raw)
        if not items:
            if spec.required:
                errors.append(f"{spec.name}: обязательное поле")
            continue
        if not spec.multi and len(items) > 1:
            errors.append(f"{spec.name}: допускается одно значение")
        converted = _convert(spec, items, errors)
        if converted:
            facets[spec.name] = tuple(converted)
    return FormValues(facets=facets, errors=tuple(errors))


def _items(raw: object) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        text = raw.strip()
        return [item.strip() for item in text.split(",") if item.strip()] if text else []
    if isinstance(raw, (list, tuple)):
        return [str(item).strip() for item in raw if str(item).strip()]
    return [str(raw)]


def _convert(spec: FieldSpec, items: list[str], errors: list[str]) -> list[object]:
    from datetime import UTC, datetime

    from axislar_core.contracts import CategoricalValue, DateValue, MeasurableValue, TextValue

    result: list[object] = []
    for item in items:
        if spec.kind == AxisKind.DATE.value:
            try:
                moment = datetime.fromisoformat(item).replace(tzinfo=UTC)
            except ValueError:
                errors.append(f"{spec.name}: ожидается дата ГГГГ-ММ-ДД")
                continue
            result.append(DateValue(value=moment.timestamp()))
        elif spec.kind == AxisKind.MEASURABLE.value:
            try:
                result.append(MeasurableValue(value=float(item)))
            except ValueError:
                errors.append(f"{spec.name}: ожидается число")
        elif spec.kind == AxisKind.TEXT.value:
            result.append(TextValue(value=item))
        else:
            if spec.options and item not in spec.options:
                errors.append(f"{spec.name}: значение {item!r} вне словаря")
                continue
            result.append(CategoricalValue(value=item))
    return result


def render_note(
    template: TemplateSpec,
    values: Mapping[str, object],
    *,
    entity_id: str | None = None,
) -> str:
    """Отрендерить заметку из шаблона и значений (ADR-0037 §2).

    Плагин рисует, продукт решает: frontmatter собирается из полей, тело —
    заголовок и секции по осям. Ничего не пишется: результат отдаётся наружу.
    """
    checked = validate_values(template, values)
    if not checked.ok:
        raise ValueError("; ".join(checked.errors))
    lines = ["---"]
    if entity_id:
        lines.append(f"id: {entity_id}")
    lines.append(f"kind: {template.kind}")
    for spec in visible_fields(template, values):
        converted = checked.facets.get(spec.name, ())
        if not converted:
            continue
        rendered = ", ".join(_render_value(item) for item in converted)
        lines.append(
            f"{spec.name}: [{rendered}]" if len(converted) > 1 else f"{spec.name}: {rendered}"
        )
    lines.extend(["---", "", f"# {template.title or template.name}", ""])
    for section in template.sections:
        lines.extend([f"## {section}", ""])
    return "\n".join(lines)


def _render_value(value: object) -> str:
    from axislar_core.contracts import DateValue, MeasurableValue, ReferenceValue

    if isinstance(value, DateValue):
        return datetime.fromtimestamp(value.value, tz=UTC).date().isoformat()
    if isinstance(value, MeasurableValue):
        return str(int(value.value)) if float(value.value).is_integer() else str(value.value)
    if isinstance(value, ReferenceValue):
        return f"[[{value.target}]]"
    return str(getattr(value, "value", value))
