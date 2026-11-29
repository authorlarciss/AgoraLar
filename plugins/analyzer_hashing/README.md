# agoralar-analyzer-hashing

Детерминированный эмбеддер для [AgoraLar](https://github.com/authorlarciss/AgoraLar):
текст → `float32`-вектор (256 измерений), который крепится к объекту под
ролью `embedding` и позволяет искать похожие через `agoralar similar`.

Это **не** семантическая модель: мешок слов, разложенный хэшами токенов.
Честно и полезно для тестов шва «текст → вектор → близость», работы офлайн
и как эталон формата. Настоящая модель ставится отдельным плагином с тем же
форматом и ключом модели `plugin@version`.

```toml
[plugins.hashing]
dims = 256
```

```bash
agoralar analyze --id <note> --analyzer hashing \
  --input-role body --output-role embedding --apply
agoralar similar --text "cyberpunk" --embedder hashing
```

Плагин продукта (вид `analyzer`, entry point `agoralar.analyzer`), без
зависимостей; требует `axislar-contract>=7,<8`.
