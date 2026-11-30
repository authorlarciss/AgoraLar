# HANDOFF 2026-11-29: состояние, правила, планы

Этот файл — точка входа после сброса контекста. Читать вместе с
`.dsh/AGENT-GUIDE.md`, `.dsh/PROGRESS.md`, `lambda/PLAN.md` и ADR-0027–0038.
Живая копия в `.dsh/HANDOFF-2026-11-29.md`; при расхождении верь этой. Всё, что ниже, —
фактическое состояние, а не намерения.

## 0. Кратко: что за система

Три слоя:
- AxisLar (ядро + контракт): многомерная модель: kind, оси (категориальные,
  измеримые, ссылки), артефакты по хэшу, запросы, провенанс.
- AgoraLar (middleware): API v1, CLI, реестр плагинов, реестр проектов,
  синхронизация, анализаторы, шаблоны (в планах), состояние.
- AgoraLarUI: статика интерфейса поверх API v1.
- AgoraLarShell: Electron-оболочка, запускает middleware, pairing, окно,
  меню проектов, упаковка (в планах).

Куда идём: AgoraLar — среда работы по осям, а не менеджер папок.
Источник только читается; дерево каталогов — эвристика импорта. Работа:
таблицы, представления, статистика, граф. Книга/видео/деревья навыков —
примеры, не режимы. Решения: ADR-0033–0038.

## 1. Что было до этого захода (кратко)

- Проект вырос из BaseLar; продукт прошёл фазы 0–5: CLI, HTTP API v1,
  редактор, граф, мастер проекта, журнал/undo, автосинхронизация, образ
  ghcr. Ядро дошло до 0.15.0 (контракт 6), продукт до 0.41.0.
- Фаза 6: 6.1 extractor/ffprobe. Потоковые артефакты были только ADR-0027
  со статусом «предложено»; продукт 0.41.0, ядро 0.15.0, 501 тест / 91%.
- В этом заходе выпущены контракт 7, близость, изображения, поток в UI,
  вынос UI, оболочка, реестр проектов, pairing, распил CLI/HTTP и продуктовая
  рамка ADR-0033–0038.

## 2. Что сделано в этом заходе

### Ядро AxisLar
- 0.16.0 / contract 7.0.0: `put_artifact_stream`, `open_artifact`,
  `ArtifactWrite`, `ARTIFACT_SIZE_MISMATCH`, `validate_artifact_capability`,
  контрактный набор потоков.
- 0.16.1 / contract 7.1.0: `adopt_artifact` (ADR-0028) — каталог без байтов
  для обёрток; без него `store_json` считал файловые артефакты висячими.
- 0.17.0 / contract 7.2.0: близость — `SimilarHit`, `ISimilarityIndex`,
  `Capability.SIMILARITY_SEARCH`, формат эмбеддинга (`float32` LE, роль
  `embedding`, ключ `plugin@version`), `run_similarity_index_contract`.
- ADR ядра 0027–0029. 354 теста, 96%.

### Продукт AgoraLar (релизы)
- 0.42.0: контракт 7; json/sqlite формат 3, байты файлами; CLI потоком;
  pin-contract 7; все плагины перевыпущены.
- 0.43.0: `similar_entity`, CLI `similar`, перебор в json/sqlite.
- 0.44.0: `similar --text`, встроенный hashing (позже вынесен).
- 0.45.0: встроенный анализатор image (превью PNG, Pillow extra).
- 0.46.0: артефакты и анализ в UI, `GET /artifacts/{hash}/raw`,
  `POST /objects/{id}/analyze`, `analyze_entity`.
- 0.46.1: покрытие 91% → 93% (568 тестов).
- 0.47.0: UI вынесен в отдельный пакет `agoralar-ui`; встроенная статика
  deprecated fallback; `make ui-sync`.
- 0.48.0: автопоиск UI через entry point `agoralar.ui`, `requires_api`,
  extra `agoralar[ui]`; `/health` и `/status` показывают выбранный UI.
- 0.49.0: serve открывал браузер (позже пересмотрено).
- 0.50.0: нативное окно — основной UI (ADR-0026), браузер только `--open`.
- 0.51.0: hashing и image — плагины `agoralar-analyzer-hashing`/`-image`;
  builtin-анализаторов в beta нет.
- 0.52.0: реестр проектов (`registry.sqlite`, XDG, projects/<id>), CLI
  `project add/list/show/remove/relink`; данные вне архива.
- 0.53.0: pairing `/api/v1/pair` + cookie-аутентификация (`--session-auth`);
  HTTP-реестр `/api/v1/projects` (list/add/get/touch/relink/delete).
- 0.54.0: `serve --ready-json` (JSON-строка с портом для shell).
- 0.54.1: исправлено, что `--session-auth` терялся по дороге.
- 0.55.0: `serve --project ID` — store в projects/<id>/vault.sqlite3,
  base=папка, filesystem root=папка; shell переключает проект рестартом.
- 0.55.1: `/api/v1/recent` из реестра, а не из legacy recent.json.
  Тег поставлен в конце захода; CI должен опубликовать (проверить PyPI).
- 8.2: cli.py 1397 → 207 строк, http_api.py 1371 → 294; команды и роутеры
  в модулях; поведение сохранено.
- Тесты: 609, покрытие 93%, mypy strict.

### UI (AgoraLarUI)
- 0.1.0: статика вынесена, npm check/build, CLI `agoralar-ui`.
- 0.1.1: `agoralar-ui path`.
- 0.2.0: entry point `agoralar.ui`, `resolve()`, `requires_api = ">=1,<2"`.
- PyPI 0.2.0.

### Shell (AgoraLarShell, public)
- Electron main: запуск middleware (`agoralar serve --ready-json`),
  чтение порта, health, pairing, cookie в сессию Electron, окно.
- Меню проектов: добавить папку, открыть проект (рестарт с --project),
  touch; при старте открывается последний существующий проект.
- lib/middleware.js, lib/client.js; node --test на фейковом middleware; CI.
- GUI в песочнице не проверялся.

### Документы
- ADR продукта 0027–0038 (границы, запуск/pairing, реестр, плагины,
  упаковка, нейминг, среда по осям, владение/режимы, хранилище/views,
  ссылки/id, шаблоны, универсальность).
- PLAN: фазы 8 и 9. PROGRESS обновлён. AGENT-GUIDE обновлён.
- README: «Куда идёт продукт».

## 3. Текущее состояние (проверять, а не верить)

Версии:
- axislar-core 0.17.0; axislar-contract 7.2.0.
- agoralar: HEAD 0.55.1, тег v0.55.1; PyPI на момент отчёта мог ещё
  показывать 0.55.0 (индекс отстаёт; проверить /pypi/agoralar/0.55.1/json).
- agoralar-ui 0.2.0.
- плагины: json 0.5.9, sqlite 0.4.9, filesystem 0.3.8, sql 0.2.8,
  http 0.2.8, markdown 0.1.4, text 0.1.6, hashing 0.1.0, image 0.1.0,
  ffprobe 0.1.1.
- shell: репозиторий main, без PyPI.

Репозитории (ветки):
- AxisLar: nu (dev), omega (релизы). Контракт в contract/.
- AgoraLar: nu, omega. .dsh не коммитится.
- AgoraLarUI: main.
- AgoraLarShell: main.

Гейты:
- Ядро: 354 теста, 96%.
- Продукт: 609 тестов, 93%, mypy strict по 182 файлам.
- UI: 8 pytest, npm check.
- Shell: 5 node-тестов, npm check.

Внешние настройки:
- PyPI trusted publishers: agoralar, все плагины, agoralar-ui,
  analyzer-hashing, analyzer-image. Новый проект = pending publisher.
- AUR-аккаунт/SSH ещё понадобится для agoralar-bin (8.6).
- Образ: ghcr.io/authorlarciss/agoralar:0.55.0/latest (0.55.1 подтверждён).

## 4. Границы и правила

- Ядро не знает продукт. Продукт/плагины видят ядро только через
  axislar_core.contracts.
- В gamma нет доменной логики; в UI нет Python; shell не знает БД/домен.
- Доменные режимы запрещены: книга/видео/скиллы — только примеры и профили.
- Источник только читается; правки — только internal-копия (ADR-0034).
- Ссылки — по id; markdown — проекция; переименования транзакционны.
- Шаблоны — данные, генератор в продукте, плагин только рендерит.
- Покрытие продукта не ниже 93%.
- ADR не редактируются: новое решение = новый ADR. Следующие номера:
  ядро 0030, продукт 0039.
- CHANGELOG атомарен с версией; версия в nu/mu/public/__init__.py.
- Документация стареет: меняешь версию/контракт — PLAN, README, CHANGELOG,
  PROGRESS/NOTES.
- `.dsh/` не коммитить.
- Секретов в репозитории нет; публикация по OIDC.

## 5. Планы

Ближайшая очередь:
1. [x] Выпуск 0.55.1 проверен (PyPI, образ ghcr 0.55.1) — 2026-12-05.
2. 8.6 упаковка: tar.zst + PKGBUILD agoralar-bin (AUR) + AppImage,
   встроенный python-build-standalone. Нужен AUR-аккаунт владельца.
3. Фаза 9 (ADR-0033–0038):
   - 9.2 профили источников: зоны/глубина как эвристика, exclude
     (.obsidian, шаблоны, exports), извлечение kind/осей/ссылок, отчёт
     «не распознано»; три фикстуры: заметки, видео, JSON-скиллы.
   - 9.3 режимы viewer/internal: анализ без правок, развилка, copy с
     проверкой размера/места, move только по подтверждению.
   - 9.4 внутреннее хранилище: notes/ как vault Obsidian, media/blobs,
     index.sqlite3, views/ (симлинк-зеркала только чтение), reindex.
   - 9.5 ссылки по id, slug--id имена, алиасы, транзакционные
     переименования, отчёт о неоднозначности/битых.
   - 9.6 шаблоны: декларативные данные, генератор из kind/схемы,
     плагин-движок, условные поля depends_on/when; потом форматтер.
   - 9.7 UI: таблица по осям, сохранённые представления, агрегаты/
     статистика, граф; добавление файлов по шаблону; открыть вовне.
4. Фаза 7 (экосистема: гайд «свой плагин», cookbook, onboarding) —
   после того, как продукт пригоден внешнему пользователю.

## 6. Известные ограничения и грабли

- GUI Electron в песочнице не проверить; shell проверен на швах и реальном
  middleware через node-тесты.
- Статика в колесе agoralar осталась deprecated fallback; канон — UI.
- routes/objects.py 306 строк (цель <300), остальное распилено.
- UI `/api/v1/recent` теперь из реестра; после релиза проверить.
- `uv tool install "agoralar[ui]"` выносит в PATH только agoralar;
  agoralar-ui ставится отдельным `uv tool install agoralar-ui==0.2.0`.
  Для shell AGORALAR_UI_DIR не нужен: middleware находит UI сам.
- PyPI: simple-индекс отстаёт на 1–2 минуты; uv lock не поднимает ядро без
  `--refresh --upgrade-package`. Новые проекты требуют pending publisher.
- `gh repo create --push` падал из-за SSH; push с
  `GIT_SSH_COMMAND='ssh -F /dev/null'`.
- Electron: cookie pairing нужно класть в `session.defaultSession`, иначе
  UI получает 401. Уже исправлено.
- `--project` обязателен для рабочего контекста: без него source filesystem
  без root и пустое хранилище.
- Legacy `recent.json` и маркеры проектов остались для старых сценариев,
  но реестр — источник истины (ADR-0029). Маркеры в архив больше не пишем.
- Тесты: 99–129 warning'ов pytest (asyncio/прочее), не блокеры; при
  случае разобрать.

## 7. Как проверить руками

Минимально:
```
uv tool install --force "agoralar[ui]==0.55.1"
agoralar --version
agoralar-ui path    # если не установлен отдельно — путь через uv tool venv
```
Shell:
```
cd AgoraLarShell && npm install
AGORALAR_BIN="$(command -v agoralar)" npm start
```
Ожидаемо: окно, последний проект из реестра открыт, меню «Проекты»,
синхронизация работает (root = папка проекта), в архиве новых файлов нет.

Данные:
```
AGORALAR_DATA_HOME=/tmp/agl agoralar project add /path
agoralar project list --json
ls ~/.local/share/agoralar   # registry.sqlite, projects/
```

API/pairing:
```
agoralar serve --project <id> --token t --session-auth --ready-json
curl -X POST -H 'Authorization: Bearer t' /api/v1/pair
```
Далее запросы с Cookie.

## 8. Что читать следующему агенту

1. .dsh/HANDOFF-2026-11-29.md (этот файл).
2. .dsh/PROGRESS.md — очередь.
3. lambda/PLAN.md — фазы 8–9, критерии.
4. ADR продукта 0033–0038 (рамка), 0027–0032 (приложение),
   0025–0026 (UI/окно).
5. lambda/DELIVERY.md — что делать следующим и когда релизить.
6. .dsh/AGENT-GUIDE.md — грабли, релиз, правила.
6. AxisLar/lambda/DOMAIN.md и ADR 0027–0029 — модель/контракт.
7. .dsh/NOTES.md — свежие грабли.

## 9. Следующий конкретный шаг

Не начинать с UI-фич. Сначала 9.2: профиль источника как данные +
три приёмочные фикстуры (Obsidian-заметки, видео, JSON-скиллы), с отчётом
«что распознано/что нет». Это проверит универсальность до того, как
вкладываться в шаблоны и внутреннее хранилище. Параллельно можно закрыть
8.6 упаковку, если нужен установщик.
