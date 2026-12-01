"""Модуль CLI: шаблон формы и проверка значений (ADR-0037)."""

from __future__ import annotations

import argparse
import json
import sys

from nu.psi.contracts.beta import (
    generate_template,
    load_project_settings,
    render_note,
    validate_values,
)
from nu.psi.product import Product


async def run_form(args: argparse.Namespace, product: Product) -> int:
    """Показать форму, сгенерированную из схемы, или проверить значения."""
    schema = await product.core.schema()
    required = [item.strip() for item in (args.required or "").split(",") if item.strip()]
    template = None
    if args.template:
        declared = load_project_settings(product.base).templates.get(args.template)
        if declared is None:
            print(f"error: шаблон {args.template!r} не объявлен в project.toml", file=sys.stderr)
            return 2
        template = declared
    if template is None:
        template = generate_template(schema, name=args.name or "object", required=required)
    if args.check:
        values = {}
        for item in args.check:
            key, separator, raw = item.partition("=")
            if not separator:
                print(f"error: bad --check {item!r}, expected field=value", file=sys.stderr)
                return 2
            values[key.strip()] = raw.strip()
        result = validate_values(template, values)
        for error in result.errors:
            print(f"error: {error}", file=sys.stderr)
        if args.json and result.ok:
            print(
                json.dumps(
                    {
                        name: [getattr(v, "value", None) for v in values]
                        for name, values in result.facets.items()
                    },
                    ensure_ascii=False,
                )
            )
        if args.render and result.ok:
            print(render_note(template, values))
            return 0
        print("поля в порядке" if result.ok else f"ошибок: {len(result.errors)}")
        return 0 if result.ok else 2
    if args.json:
        print(json.dumps(template.as_dict(), ensure_ascii=False, indent=2))
        return 0
    print(f"шаблон {template.name} ({template.kind}): полей {len(template.fields)}")
    for field_spec in template.fields:
        mark = " *" if field_spec.required else ""
        extra = f" [{'|'.join(field_spec.options)}]" if field_spec.options else ""
        print(f"  {field_spec.name}: {field_spec.kind}{mark}{extra}")
    return 0
