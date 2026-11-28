"""Тема интерфейса: диалоги не должны быть «белым на белом».

Регрессия 0.37.0: при `color-scheme: light dark` в тёмной теме диалог мастера
имел жёсткий `background: #fff` при унаследованном белом тексте — окно
выглядело пустым, а кнопки были невидимы.
"""

from __future__ import annotations

from pathlib import Path

CSS = Path(__file__).resolve().parents[2] / "nu" / "gamma" / "public" / "static" / "style.css"


def dialog_block() -> str:
    text = CSS.read_text(encoding="utf-8")
    start = text.index(".dialog {")
    return text[start : text.index("}", start)]


def test_dialog_uses_theme_colors() -> None:
    block = dialog_block()
    assert "background: Canvas" in block, "фон диалога должен следовать теме"
    assert "color: CanvasText" in block
    assert "#fff" not in block


def test_dialog_fits_screen() -> None:
    block = dialog_block()
    assert "max-height: 85vh" in block, "длинный диалог должен скроллиться внутри"
    assert "overflow: auto" in block
    assert "width: min(32rem, 92vw)" in block, "диалог не должен вылезать за экран"
