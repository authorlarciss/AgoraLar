# AgoraLar UI

Отдельный интерфейс [AgoraLar](https://github.com/authorlarciss/AgoraLar):
статика поверх HTTP API v1. Продукт больше не обязан содержать UI — он отдаёт
API и умеет обслуживать внешний каталог.

## Сборка и запуск

```bash
npm run check
npm run build          # dist/ = index.html + static/
agoralar serve --port 8000 --allow-origin http://127.0.0.1:5173 --ui dist
# отдельный статический сервер для UI:
npx http-server dist -p 5173        # либо python3 -m http.server 5173 -d dist
```

UI по умолчанию работает same-origin. Для отдельного origin задайте базу API
до загрузки `app.js` (например, отдельным `config.js`):

```html
<script>window.AGORALAR_API_BASE = 'http://127.0.0.1:8000';</script>
```

Запросы тогда идут с `credentials: include`, а продукт проверяет
`--allow-origin` и сессионную cookie. Встроенная статика в колесе осталась
fallback'ом и помечена deprecated — см. ADR-0023 продукта.

## Версии

`package.json` версия — версия UI. Совместимость с API задаётся якорем
`requires_api = ">=1,<2"`: UI v0 работает с API v1.
