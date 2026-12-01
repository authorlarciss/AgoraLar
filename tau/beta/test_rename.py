"""Переименование: имя, файл и ссылки разом (ADR-0036)."""

from __future__ import annotations

from pathlib import Path

from axislar_core.contracts import Entity, EntityId, TextValue

from nu.beta.public.reindex import ParsedNote, parse_note
from nu.beta.public.rename import apply_rename, plan_rename


def entity(note_id: str, name: str) -> Entity:
    return Entity(id=EntityId(note_id), kind="note", facets={"name": (TextValue(value=name),)})


TARGET = entity("11111111-2222-3333-4444-555555555555", "Старое имя")
OTHER = entity("99999999-2222-3333-4444-555555555555", "Другая")

SOURCE = """---
id: 99999999-2222-3333-4444-555555555555
name: Другая
---

Ссылка: [[Старое-имя--11111111|по-старому]].
"""


def notes(*texts: str) -> list[ParsedNote]:
    return [parse_note(f"n{index}.md", text) for index, text in enumerate(texts)]


def test_plan_updates_links_and_file_name() -> None:
    plan = plan_rename(TARGET, "Новое имя", notes(SOURCE))
    assert plan.new_path == "Новое-имя--11111111.md"
    assert plan.old_path == "Старое-имя--11111111.md"
    assert "Новое-имя--11111111|по-старому" in plan.edits[0].text
    assert "aliases" not in plan.edits[0].text, "алиасы живут в объекте, не в тексте"
    assert plan.aliases == ("Старое имя",)


def test_summary_is_human_readable() -> None:
    plan = plan_rename(TARGET, "Новое имя", notes(SOURCE))
    text = plan.summary()
    assert "Старое имя → Новое имя" in text
    assert "правок в файлах: 1" in text
    assert "алиасы: Старое имя" in text


def test_unrelated_links_are_untouched() -> None:
    text = SOURCE + "\nЕщё ссылка: [[Другая--99999999]].\n"
    plan = plan_rename(TARGET, "Новое имя", notes(text))
    assert "Другая--99999999" in plan.edits[0].text, "чужая ссылка не тронута"
    assert "Новое-имя--11111111" in plan.edits[0].text


def test_apply_rewrites_and_removes_old_file(tmp_path: Path) -> None:
    root = tmp_path / "notes"
    root.mkdir()
    old = root / "Старое-имя--11111111.md"
    old.write_text("---\nid: 11111111\n---\n", encoding="utf-8")
    plan = plan_rename(TARGET, "Новое имя", notes(SOURCE))
    written = apply_rename(plan, tmp_path)
    assert written, "правки записаны"
    assert (root / "n0.md").read_text(encoding="utf-8").count("Новое-имя--11111111") == 1
    assert not old.exists(), "старый файл убран"


def test_ambiguous_names_are_reported() -> None:
    plan = plan_rename(TARGET, "Новое имя", notes(SOURCE))
    assert plan.ambiguous == (), "имя свободно"


def test_alias_limit() -> None:
    from nu.beta.public.rename import ALIAS_LIMIT

    assert ALIAS_LIMIT >= 1


def test_own_note_without_name_line_is_kept() -> None:
    text = "---\nid: 11111111-2222-3333-4444-555555555555\n---\nтело\n"
    plan = plan_rename(TARGET, "Новое имя", notes(text))
    assert plan.edits[0].text == text, "нет строки имени — текст не трогаем"


def test_ambiguous_target_name_is_reported() -> None:
    clash = parse_note("Новое-имя--ffffffff.md", "---\nid: other\nname: Новое имя\n---\n")
    plan = plan_rename(TARGET, "Новое имя", [clash])
    assert plan.ambiguous == ("Новое-имя--ffffffff.md",)


def test_aliases_are_limited_and_deduplicated() -> None:
    from axislar_core.contracts import CategoricalValue

    from nu.beta.public.rename import ALIAS_LIMIT

    facets = dict(TARGET.facets)
    facets["aliases"] = tuple(CategoricalValue(value=f"a{index}") for index in range(15))
    entity = TARGET.model_copy(update={"facets": facets})
    plan = plan_rename(entity, "Новое имя", [])
    assert len(plan.aliases) <= ALIAS_LIMIT
    assert len(set(plan.aliases)) == len(plan.aliases)
