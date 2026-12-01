"""Шаблоны как данные и генератор форм (ADR-0037)."""

from __future__ import annotations

from axislar_core.contracts import AxisDefinition, AxisKind, DateValue, StorageSchema, TextValue

from nu.beta.public.forms import (
    generate_template,
    validate_values,
    visible_fields,
)

SCHEMA = StorageSchema(
    axes=(
        AxisDefinition(name="name", kind=AxisKind.TEXT, sortable=True),
        AxisDefinition(name="kind_of", kind=AxisKind.CATEGORICAL, strict=True, values=("a", "b")),
        AxisDefinition(name="tags", kind=AxisKind.CATEGORICAL, multi=True),
        AxisDefinition(name="created", kind=AxisKind.DATE),
        AxisDefinition(name="duration", kind=AxisKind.MEASURABLE),
    )
)


def test_template_is_generated_from_schema() -> None:
    template = generate_template(SCHEMA, name="note", required=["name"])
    assert [field.name for field in template.fields] == [
        "name",
        "kind_of",
        "tags",
        "created",
        "duration",
    ]
    name_field = template.fields[0]
    assert name_field.required is True
    assert name_field.kind == "text"
    strict = next(field for field in template.fields if field.name == "kind_of")
    assert strict.options == ("a", "b")
    assert template.as_dict()["kind"] == "note"


def test_form_is_json_ready() -> None:
    template = generate_template(SCHEMA)
    data = template.as_dict()
    assert isinstance(data["fields"], list)
    assert data["fields"][0]["name"] == "name"


def test_depends_on_hides_fields() -> None:
    template = generate_template(SCHEMA, depends={"duration": ("kind_of", ("a",))})
    hidden = visible_fields(template, {"kind_of": "b"})
    assert "duration" not in [field.name for field in hidden]
    shown = visible_fields(template, {"kind_of": ["a", "b"]})
    assert "duration" in [field.name for field in shown]


def test_validation_converts_types() -> None:
    template = generate_template(SCHEMA, required=["name", "created"])
    result = validate_values(
        template,
        {"name": "Berserk", "created": "2025-01-29", "duration": "122.5", "tags": "a, b"},
    )
    assert result.ok
    assert isinstance(result.facets["created"][0], DateValue)
    assert isinstance(result.facets["name"][0], TextValue)
    assert len(result.facets["tags"]) == 2


def test_validation_reports_missing_and_wrong_values() -> None:
    template = generate_template(SCHEMA, required=["name", "kind_of"])
    result = validate_values(template, {"kind_of": "c", "created": "вчера", "duration": "много"})
    errors = " | ".join(result.errors)
    assert "name: обязательное поле" in errors
    assert "вне словаря" in errors
    assert "ожидается дата" in errors
    assert "ожидается число" in errors


def test_single_valued_axis_rejects_two_values() -> None:
    template = generate_template(SCHEMA)
    result = validate_values(template, {"name": "a, b"})
    assert any("одно значение" in error for error in result.errors)


def test_render_note_puts_values_in_frontmatter() -> None:
    from nu.beta.public.forms import render_note

    template = generate_template(SCHEMA, name="note", required=["name"])
    text = render_note(template, {"name": "Berserk", "created": "2025-01-29"}, entity_id="e1")
    assert text.startswith("---\nid: e1\nkind: note")
    assert "name: Berserk" in text
    assert "created: 2025-01-29" in text
    assert "tags" not in text, "пустые поля в frontmatter не пишутся"


def test_render_note_rejects_bad_values() -> None:
    import pytest

    from nu.beta.public.forms import render_note

    template = generate_template(SCHEMA, required=["name"])
    with pytest.raises(ValueError, match="обязательное поле"):
        render_note(template, {})


def test_sections_are_rendered() -> None:
    from nu.beta.public.forms import TemplateSpec, render_note

    template = TemplateSpec(name="skill", sections=("Описание", "Эффекты"))
    text = render_note(template, {})
    assert "## Описание" in text and "## Эффекты" in text
