"""UI 6.5: превью артефактов и кнопка анализа не теряются в статике."""

from __future__ import annotations

from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "nu" / "gamma" / "public" / "static"


def test_app_has_artifact_preview_and_analyze() -> None:
    source = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "renderArtifacts" in source
    assert "/raw" in source, "превью грузится потоковым маршрутом"
    assert "/analyze" in source
    assert "derived_by" in source, "провенанс показывается рядом с артефактом"


def test_styles_have_artifact_preview() -> None:
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    assert ".artifact-preview" in css
    assert "max-height" in css
