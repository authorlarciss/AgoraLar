# Changelog

## [0.1.0] - 2026-12-04

- Первый перенос статики из `agoralar` (этап S4): `index.html`, `app.js`,
  `style.css` как отдельный проект; сборка `npm run build` в `dist/`.
- Поддержка отдельного origin через `window.AGORALAR_API_BASE`; запросы с
  cookie, raw-артефакты учитывают базу API.
