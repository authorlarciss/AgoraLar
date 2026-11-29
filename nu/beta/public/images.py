"""Встроенный анализатор изображений: превью без похода в сеть (6.4).

Контракт тот же, что у текстового анализатора: байты + `media_type` →
`(роль, байты, media_type)`. Плагин не нужен: превью — это уменьшение
картинки, а не модель, и держать ради него отдельный дистрибутив с
обязательным Pillow смысла нет. Pillow подключается extra `agoralar[image]`;
без него анализатор честно говорит, чего не хватает, и не притворяется
пустым результатом.

Задача одна: тяжёлое изображение сводится к превью, которое дешево отдать
клиенту. Пропорции сохраняются, апскейла нет, формат — PNG (без потерь,
альфа сохраняется).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from io import BytesIO
from typing import Any

from nu.psi.contracts.alpha import PluginKind, PluginManifest

#: Имя анализатора: попадает в `Provenance.plugin`.
NAME = "image"

#: Версия алгоритма: смена = новый `derived_by`.
VERSION = "1"

#: Роль результата по умолчанию.
DEFAULT_ROLE = "preview"

#: Максимальная сторона превью по умолчанию (пиксели).
DEFAULT_MAX_PX = 512

#: Формат превью: без потерь и с альфой.
PREVIEW_MEDIA_TYPE = "image/png"

#: Что считаем изображением на входе.
IMAGE_MEDIA_TYPES = ("image/",)


class MissingDependencyError(RuntimeError):
    """Pillow не установлен: extra `agoralar[image]` не поставлен."""


@dataclass(slots=True)
class ImagePreviewAnalyzer:
    """Уменьшенная копия изображения под ролью `preview`."""

    max_px: int = DEFAULT_MAX_PX
    role: str = DEFAULT_ROLE

    @property
    def version(self) -> str:
        return VERSION

    def describe(self) -> str:
        return f"image-preview {VERSION}: image/* → {self.role} ({PREVIEW_MEDIA_TYPE})"

    def accepts(self, media_type: str) -> bool:
        return any(media_type.startswith(prefix) for prefix in IMAGE_MEDIA_TYPES)

    def analyze(self, data: bytes, media_type: str) -> tuple[str, bytes, str]:
        """Изображение → `(preview, PNG, image/png)` без апскейла."""
        if not self.accepts(media_type):
            raise ValueError(f"image analyzer does not accept {media_type!r}")
        if self.max_px < 1:
            raise ValueError("max_px must be at least 1")

        image_module = _pillow()
        try:
            with image_module.open(BytesIO(data)) as image:
                image.load()
                thumbnail = image.copy()
        except OSError as error:  # Pillow кидает OSError на битые байты
            raise ValueError(f"cannot decode image {media_type!r}: {error}") from error

        thumbnail.thumbnail((self.max_px, self.max_px), image_module.Resampling.LANCZOS)
        output = BytesIO()
        thumbnail.save(output, format="PNG")
        return self.role, output.getvalue(), PREVIEW_MEDIA_TYPE


def _pillow() -> Any:
    """Pillow с ленивым импортом: без extra продукт остаётся лёгким."""
    try:
        from PIL import Image
    except ImportError as error:  # pragma: no cover - зависит от окружения
        raise MissingDependencyError(
            "для анализа изображений нужен Pillow: установите extra "
            "`agoralar[image]` (pip install 'agoralar[image]')"
        ) from error
    return Image


def create_image_analyzer(options: Mapping[str, Any]) -> ImagePreviewAnalyzer:
    """Фабрика встроенного анализатора: размер превью и роль из настроек."""
    return ImagePreviewAnalyzer(
        max_px=int(options.get("max_px", DEFAULT_MAX_PX)),
        role=str(options.get("role", DEFAULT_ROLE)),
    )


def image_manifest() -> PluginManifest:
    """Манифест встроенного анализатора изображений (ADR-0011)."""
    return PluginManifest(
        name=NAME,
        kind=PluginKind.ANALYZER,
        requires_contract=">=7,<8",
        factory=create_image_analyzer,
    )


__all__ = [
    "DEFAULT_MAX_PX",
    "DEFAULT_ROLE",
    "IMAGE_MEDIA_TYPES",
    "NAME",
    "PREVIEW_MEDIA_TYPE",
    "VERSION",
    "ImagePreviewAnalyzer",
    "MissingDependencyError",
    "create_image_analyzer",
    "image_manifest",
]
