"""ffprobe как extractor: факты вместо превью (6.1).

Плагин не импортирует ядро и продукт: контракт структурный
(`accepts`/`extract`/`version`/`describe`), поэтому пакет остаётся независимым.

Что отдаём: `duration` (секунды), `width`, `height`, `codec` первого
видеопотока. Тип факта определяет схема продукта: объявлена измеримая ось —
станет числом, объявлена категориальная — строкой.

Ошибки не глотаем: нет `ffprobe`, файл не читается, JSON не разобрался —
исключение с понятным текстом. Пустые факты хуже ошибки: они молча
материализовали бы «нет данных» как «данные».
"""

from __future__ import annotations

import contextlib
import json
import shutil
import subprocess
import tempfile
from collections.abc import Mapping

#: Версия контракта ядра, с которым совместим плагин.
REQUIRES_CONTRACT = ">=8,<9"

#: Версия алгоритма: попадает в провенанс, смена = новый `derived_by`.
VERSION = "0.1.0"

#: Что считаем видео.
VIDEO_PREFIXES = ("video/", "application/octet-stream")

#: Сколько ждать ffprobe на файле, секунды.
TIMEOUT = 120


class FfprobeError(RuntimeError):
    """ffprobe недоступен или не смог разобрать файл."""


class FfprobeExtractor:
    """Извлекатель фактов видео через `ffprobe`."""

    version = VERSION

    def __init__(self, executable: str = "ffprobe", timeout: int = TIMEOUT) -> None:
        self.executable = executable
        self.timeout = timeout

    def describe(self) -> str:
        return f"ffprobe ({self.executable}): duration, width, height, codec"

    def accepts(self, media_type: str) -> bool:
        return media_type.startswith(VIDEO_PREFIXES)

    def extract(self, data: bytes, media_type: str) -> Mapping[str, object]:
        if not data:
            raise FfprobeError("пустые байты: ffprobe нечего разбирать")
        binary = shutil.which(self.executable)
        if binary is None:
            raise FfprobeError(f"{self.executable} не найден в PATH (нужен пакет ffmpeg)")
        # ffprobe для контейнеров требует seek, поэтому пишем во временный файл,
        # а не кормим через stdin.
        suffix = _suffix(media_type)
        with tempfile.NamedTemporaryFile(suffix=suffix) as handle:
            handle.write(data)
            handle.flush()
            command = [
                binary,
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                handle.name,
            ]
            try:
                completed = subprocess.run(
                    command, capture_output=True, timeout=self.timeout, check=False
                )
            except subprocess.TimeoutExpired as error:  # pragma: no cover - время
                raise FfprobeError(f"ffprobe не уложился в {self.timeout} с") from error
        if completed.returncode != 0:
            message = completed.stderr.decode("utf-8", "replace").strip()
            raise FfprobeError(f"ffprobe failed: {message or completed.returncode}")
        try:
            payload = json.loads(completed.stdout)
        except ValueError as error:
            raise FfprobeError(f"ffprobe вернул не JSON: {error}") from error
        return facts_from(payload)


def facts_from(payload: Mapping[str, object]) -> dict[str, object]:
    """Вынуть факты из JSON ffprobe; отсутствующие поля просто не попадают."""
    facts: dict[str, object] = {}
    fmt = payload.get("format")
    if isinstance(fmt, Mapping):
        duration = fmt.get("duration")
        if isinstance(duration, str | int | float):
            with contextlib.suppress(ValueError):
                facts["duration"] = float(duration)
    streams = payload.get("streams")
    if isinstance(streams, list):
        for stream in streams:
            if not isinstance(stream, Mapping):
                continue
            if stream.get("codec_type") != "video":
                continue
            for key in ("width", "height"):
                value = stream.get(key)
                if isinstance(value, int | float):
                    facts[key] = value
            codec = stream.get("codec_name")
            if isinstance(codec, str) and codec:
                facts["codec"] = codec
            break
    return facts


def _suffix(media_type: str) -> str:
    container = media_type.split("/", 1)[-1].split(";", 1)[0].strip()
    return f".{container}" if container and container.isalnum() else ".bin"


def create(options: Mapping[str, object]) -> FfprobeExtractor:
    """Фабрика: `executable` и `timeout` из конфига."""
    executable = options.get("executable")
    timeout = options.get("timeout")
    return FfprobeExtractor(
        executable=str(executable) if executable else "ffprobe",
        timeout=int(timeout) if isinstance(timeout, int) and timeout > 0 else TIMEOUT,
    )


def plugin() -> dict[str, object]:
    """Манифест плагина обычными данными (без DTO продукта)."""
    return {"requires_contract": REQUIRES_CONTRACT, "factory": create}


__all__ = [
    "FfprobeError",
    "FfprobeExtractor",
    "REQUIRES_CONTRACT",
    "VERSION",
    "create",
    "facts_from",
    "plugin",
]
