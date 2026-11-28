# agoralar-extractor-ffprobe

Extractor-плагин AgoraLar: запускает `ffprobe`, забирает `format.duration` и
первый видеопоток, отдаёт факты `duration`, `width`, `height`, `codec`.
Продукт превращает их в измеримые и категориальные оси (если они объявлены в
схеме) и помечает провенансом `derived_by`.

Нужен `ffprobe` в `PATH` (пакет `ffmpeg`). Без него плагин возвращает ошибку,
а не пустые факты.
