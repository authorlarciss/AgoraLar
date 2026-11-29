# agoralar-analyzer-image

Превью изображений: `image/*` → `image/png` под ролью `preview`
(`max_px`, пропорции, без апскейла).

```bash
pip install agoralar-analyzer-image
agoralar analyze --analyzer image --input-role original --option max_px=256 --apply
```

Плагин вида `analyzer`, entry point `agoralar.analyzer`; зависит от Pillow.
