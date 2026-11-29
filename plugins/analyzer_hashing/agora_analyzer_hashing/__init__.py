"""Детерминированный hashing-эмбеддер: текст → вектор (6.3).

Это не семантическая модель и не притворяется ею: мешок слов, разложенный
по фиксированным измерениям хэшами токенов. Зато он работает без сети,
моделей и зависимостей, даёт одинаковые байты на одинаковый текст и
закрывает шов «текст → вектор → `similar_to`». Настоящая модель
подключается отдельным плагином: формат и ключ модели те же.

Формат байтов — `float32` little-endian без заголовка, роль `embedding`
(ADR-0023/0029 ядра). Плагин не импортирует ядро: контракт анализатора
структурный, данные — обычные.
"""

from __future__ import annotations

import hashlib
import math
import re
import struct
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

#: Версия контракта ядра, с которым совместим плагин.
REQUIRES_CONTRACT = ">=7,<8"

#: Версия алгоритма: попадает в провенанс, ключ модели — `hashing@<эта>`.
VERSION = "1"

#: Роль артефакта-эмбеддинга (ADR-0023).
ROLE = "embedding"

#: Media type формата эмбеддинга.
MEDIA_TYPE = "application/vnd.axislar.embedding+float32"

#: Размерность по умолчанию: 256 float32 = 1 КиБ на объект.
DEFAULT_DIMS = 256

#: Что считаем текстом на входе.
TEXT_MEDIA_TYPES = ("text/", "application/json", "application/xml", "application/yaml")

_TOKEN_RE = re.compile(r"[\w\u0400-\u04FF]+")


@dataclass(slots=True)
class HashingEmbedder:
    """Хэшированный мешок слов, L2-нормализованный по построению."""

    dims: int = DEFAULT_DIMS

    @property
    def version(self) -> str:
        """Версия алгоритма для `Provenance.version`."""
        return VERSION

    def describe(self) -> str:
        return f"hashing {VERSION}: текст → {self.dims}-мерный эмбеддинг (косинус)"

    def accepts(self, media_type: str) -> bool:
        return any(media_type.startswith(prefix) for prefix in TEXT_MEDIA_TYPES)

    def analyze(self, data: bytes, media_type: str) -> tuple[str, bytes, str]:
        """Текст → `(embedding, float32 LE, media type формата)`."""
        if not self.accepts(media_type):
            raise ValueError(f"hashing embedder does not accept {media_type!r}")
        text = data.decode("utf-8", errors="replace")
        return ROLE, self.encode(text), MEDIA_TYPE

    def vector(self, text: str) -> tuple[float, ...]:
        """Вектор текста: сумма знаковых вкладов токенов, затем L2."""
        if self.dims < 1:
            raise ValueError("dims must be at least 1")
        values = [0.0] * self.dims
        tokens = _TOKEN_RE.findall(text.casefold())
        for token in tokens:
            digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
            number = int.from_bytes(digest, "little")
            index = number % self.dims
            values[index] += 1.0 if number & 0x100 else -1.0
        norm = math.sqrt(sum(value * value for value in values))
        if norm == 0.0:
            return tuple(values)
        return tuple(value / norm for value in values)

    def encode(self, text: str) -> bytes:
        """Вектор в байтах формата эмбеддинга."""
        return struct.pack(f"<{self.dims}f", *self.vector(text))


def create(options: Mapping[str, Any]) -> HashingEmbedder:
    """Фабрика: размерность из настроек плагина."""
    raw = options.get("dims", DEFAULT_DIMS)
    return HashingEmbedder(dims=int(raw))


def plugin() -> dict[str, Any]:
    """Манифест плагина обычными данными (ADR-0011)."""
    return {"requires_contract": REQUIRES_CONTRACT, "factory": create}


__all__ = [
    "DEFAULT_DIMS",
    "MEDIA_TYPE",
    "REQUIRES_CONTRACT",
    "ROLE",
    "TEXT_MEDIA_TYPES",
    "VERSION",
    "HashingEmbedder",
    "create",
    "plugin",
]
