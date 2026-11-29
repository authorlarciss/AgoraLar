"""UI 6.5: превью артефактов и кнопка анализа не теряются в статике."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "nu" / "gamma" / "public" / "static"
UI = ROOT / "ui"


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


def test_builtin_static_matches_external_ui() -> None:
    """ADR-0023 S4: канон — `ui/`, в колесе fallback без расхождений."""
    pairs = (
        (UI / "index.html", STATIC / "index.html"),
        (UI / "static" / "app.js", STATIC / "app.js"),
        (UI / "static" / "style.css", STATIC / "style.css"),
    )
    for canonical, fallback in pairs:
        assert canonical.read_bytes() == fallback.read_bytes(), (
            f"{fallback} отстал от {canonical}: запустите `make ui-sync`"
        )


def test_external_ui_declares_api_base_and_build() -> None:
    app = (UI / "static" / "app.js").read_text(encoding="utf-8")
    assert "AGORALAR_API_BASE" in app
    assert (UI / "scripts" / "build.mjs").is_file()
    assert (UI / "package.json").is_file()


def test_builtin_ui_is_deprecated() -> None:
    from io import StringIO

    from nu.gamma._internal.cli import warn_builtin_ui

    stream = StringIO()
    warn_builtin_ui(stream)
    assert "deprecated" in stream.getvalue()
