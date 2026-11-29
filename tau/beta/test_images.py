"""Встроенный анализатор изображений: превью, пропорции, отказы (6.4)."""

from __future__ import annotations

from io import BytesIO

import pytest
from PIL import Image

import nu.beta.public.images as images
from nu.beta.public.images import (
    PREVIEW_MEDIA_TYPE,
    ImagePreviewAnalyzer,
    MissingDependencyError,
    create_image_analyzer,
    image_manifest,
)
from nu.psi.contracts.alpha import PluginKind


def png(width: int, height: int) -> bytes:
    output = BytesIO()
    Image.new("RGB", (width, height), "red").save(output, format="PNG")
    return output.getvalue()


def test_manifest_is_plain_data() -> None:
    manifest = image_manifest()
    assert manifest.name == "image"
    assert manifest.kind is PluginKind.ANALYZER
    assert manifest.requires_contract == ">=7,<8"


def test_factory_reads_options() -> None:
    analyzer = create_image_analyzer({"max_px": 64, "role": "thumb"})
    assert analyzer.max_px == 64 and analyzer.role == "thumb"


def test_accepts_only_images() -> None:
    analyzer = ImagePreviewAnalyzer()
    assert analyzer.accepts("image/png")
    assert analyzer.accepts("image/jpeg")
    assert not analyzer.accepts("video/mp4")


def test_preview_is_smaller_and_keeps_aspect() -> None:
    analyzer = ImagePreviewAnalyzer(max_px=40)
    role, data, media_type = analyzer.analyze(png(200, 100), "image/png")
    assert role == "preview" and media_type == PREVIEW_MEDIA_TYPE
    with Image.open(BytesIO(data)) as preview:
        assert preview.size == (40, 20)
        assert preview.format == "PNG"


def test_small_image_is_not_upscaled() -> None:
    role, data, _ = ImagePreviewAnalyzer(max_px=512).analyze(png(20, 10), "image/png")
    assert role == "preview"
    with Image.open(BytesIO(data)) as preview:
        assert preview.size == (20, 10)


def test_broken_bytes_are_rejected() -> None:
    with pytest.raises(ValueError, match="cannot decode"):
        ImagePreviewAnalyzer().analyze(b"not an image", "image/png")


def test_non_image_media_type_is_rejected() -> None:
    with pytest.raises(ValueError, match="does not accept"):
        ImagePreviewAnalyzer().analyze(b"x", "text/plain")


def test_missing_pillow_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing() -> tuple[object, object]:
        raise MissingDependencyError("нужен Pillow: extra agoralar[image]")

    monkeypatch.setattr(images, "_pillow", missing)
    with pytest.raises(MissingDependencyError, match="agoralar\\[image\\]"):
        ImagePreviewAnalyzer().analyze(png(10, 10), "image/png")
