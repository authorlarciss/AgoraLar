#!/usr/bin/env bash
# Генератор STATE.md: факты о репозитории, которые агент иначе собирает руками.
#
#   scripts/state.sh          — переписать STATE.md
#   scripts/state.sh --check  — проверить, что файл не устарел (exit 1)
#
# Источники: файлы версий, git, PyPI, отметка последнего гейта. Ничего не
# додумывает: если данных нет, печатает «?».
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PY=".venv/bin/python"
OUT="STATE.md"

product_version() { "$PY" -c "import nu; print(nu.__version__)" 2>/dev/null || echo "?"; }
kernel_version()  { "$PY" -c "import axislar_core as m; print(m.__version__)" 2>/dev/null || echo "?"; }
contract_version(){ "$PY" -c "from axislar_core.contracts import CONTRACT_VERSION; print(CONTRACT_VERSION)" 2>/dev/null || echo "?"; }
# JSON-эндпоинт PyPI отдаёт latest из кэша и отстаёт на минуты после релиза
# (0.85.0 опубликован, а info.version показывает 0.84.2). Simple-индекс
# обновляется сразу, поэтому версию берём из него.
pypi_latest() {
  "$PY" -c '
import re, sys, urllib.request
pkg = sys.argv[1].replace("_", "-")
html = urllib.request.urlopen(f"https://pypi.org/simple/{pkg}/", timeout=15).read().decode()
vers = {m.group(1) for m in re.finditer(rf">{re.escape(pkg)}-(\d+\.\d+\.\d+)", html)}
print(max(vers, key=lambda v: tuple(int(x) for x in v.split("."))) if vers else "?")
' "$1" 2>/dev/null || echo "?"
}

build() {
  local pv kv cv branch tag dirty ci last_gate queue
  pv="$(product_version)"; kv="$(kernel_version)"; cv="$(contract_version)"
  branch="$(git rev-parse --abbrev-ref HEAD)"
  tag="$(git describe --tags --abbrev=0 2>/dev/null || echo none)"
  # Сам STATE.md не считаем: иначе поле «незакоммиченных» не сходится
  # никогда (файл грязен ровно потому, что мы его переписываем).
  dirty="$(git status --porcelain -- . ':(exclude)STATE.md' | wc -l | tr -d ' ')"
  # Берём последний *завершённый* запуск: свежий ещё идёт, и его conclusion
  # пустой — тогда STATE показывал «nu=» сразу после собственного пуша.
  ci="$(XDG_CACHE_HOME=/tmp/ghcache gh run list --limit 10 --json headBranch,status,conclusion \
        -q "[.[] | select(.status == \"completed\" and .headBranch == \"$branch\")][0] | \"\(.headBranch)=\(.conclusion)\"" 2>/dev/null || echo unknown)"
  last_gate="$(cat .dsh/last-gate.txt 2>/dev/null || echo "не запускался")"
  queue="$(grep -E '^\| [A-D][0-9]' lambda/DELIVERY.md 2>/dev/null | grep -v '✅' | head -3 \
           | cut -d'|' -f3 | sed 's/^ *//;s/ *$//' | sed 's/^/- /')"

  cat <<EOF
# STATE — состояние репозитория (генерируется)

Файл создан \`scripts/state.sh\` $(date -u '+%Y-%m-%dT%H:%MZ'). Руками не
править: \`make state\` перезапишет. Нужен, чтобы агент не собирал эти факты
отдельными командами.

## Версии

| Что | Версия |
|---|---|
| продукт (\`agoralar\`) | $pv |
| ядро (\`axislar-core\`) | $kv |
| контракт ядра | $cv |

## Репозиторий

| Что | Значение |
|---|---|
| ветка | $branch |
| последний тег | $tag |
| незакоммиченных файлов | $dirty |
| последний CI | $ci |
| последний гейт | $last_gate |

## Индексы (PyPI, на момент генерации)

| Пакет | Версия |
|---|---|
| agoralar | $(pypi_latest agoralar) |
| axislar-core | $(pypi_latest axislar-core) |
| axislar-contract | $(pypi_latest axislar-contract) |
| agoralar-ui | $(pypi_latest agoralar-ui) |

## Очередь (первые строки \`lambda/DELIVERY.md\`)

$queue

## Куда смотреть

- правила работы и ритуалы — \`AGENTS.md\`
- очередь шагов и релизная политика — \`lambda/DELIVERY.md\`
- фазы и критерии — \`lambda/PLAN.md\`
- решения — \`lambda/adr/\`
- новейшая история решений — \`CHANGELOG.md\`
- архив старых заметок — \`.dsh/archive/\`
EOF
}

if [ "${1:-}" = "--check" ]; then
  tmp="$(mktemp)"; build >"$tmp"
  if diff -q "$tmp" "$OUT" >/dev/null 2>&1; then echo "state: актуален"; rm -f "$tmp"; exit 0; fi
  echo "state: устарел (make state)"; rm -f "$tmp"; exit 1
fi

build >"$OUT"
echo "state: записан $OUT"
