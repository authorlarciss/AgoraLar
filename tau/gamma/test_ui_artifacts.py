"""UI 6.5: превью артефактов и кнопка анализа не теряются в статике."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "nu" / "gamma" / "public" / "static"
UI_REPO = "https://github.com/authorlarciss/AgoraLarUI"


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


def test_builtin_static_stays_usable() -> None:
    """Fallback в колесе остаётся рабочим, пока UI живёт отдельным пакетом."""
    for name in ("index.html", "app.js", "style.css"):
        assert (STATIC / name).is_file()
    app = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "AGORALAR_API_BASE" in app, "fallback умеет отдельный origin"


def test_readme_points_to_external_ui() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "agoralar-ui" in readme
    assert UI_REPO in readme


def test_builtin_ui_is_deprecated() -> None:
    from io import StringIO

    from nu.gamma._internal.cli import warn_builtin_ui

    stream = StringIO()
    warn_builtin_ui(stream)
    assert "deprecated" in stream.getvalue()
