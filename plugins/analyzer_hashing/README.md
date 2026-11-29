# agoralar-analyzer-hashing

Детерминированный hashing-эмбеддер: текст → `float32`-вектор (256 измерений)
под ролью `embedding`. Не семантическая модель — эталон формата и офлайн-режим.

```bash
pip install agoralar-analyzer-hashing
agoralar analyze --analyzer hashing --input-role body --apply
agoralar similar --text "cyberpunk" --embedder hashing
```

Плагин вида `analyzer`, entry point `agoralar.analyzer`. Без зависимостей;
требует `axislar-contract>=7,<8`.
