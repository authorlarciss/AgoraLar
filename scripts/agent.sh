#!/usr/bin/env bash
# Ритуалы агента: короткий вывод вместо длинных логов.
#
#   scripts/agent.sh status            — ветка, версия, тег, последний CI
#   scripts/agent.sh verify [версия]   — PyPI и ghcr по пакетам (одна строка на пакет)
#   scripts/agent.sh gate              — make check, только итог и причины падений
#   scripts/agent.sh release X.Y.Z     — версия+коммит+тег+пуш (проза CHANGELOG — вручную)
#   scripts/agent.sh watch TAG         — ждать CI ограниченное время и сказать итог
#
# Скрипт ничего не решает за агента: он печатает ровно то, что нужно для
# следующего шага, и не заливает мегабайты логов в контекст.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
export XDG_CACHE_HOME="${XDG_CACHE_HOME:-/tmp/ghcache}"
PY=".venv/bin/python"

version() { "$PY" -c "import nu; print(nu.__version__)"; }

cmd_status() {
  local v branch tag dirty ci
  v="$(version)"
  branch="$(git rev-parse --abbrev-ref HEAD)"
  tag="$(git describe --tags --abbrev=0 2>/dev/null || echo none)"
  dirty="$(git status --porcelain | wc -l | tr -d ' ')"
  ci="$(gh run list --limit 1 --json headBranch,conclusion \
        -q '.[] | "\(.headBranch)=\(.conclusion)"' 2>/dev/null || echo unknown)"
  echo "version=$v branch=$branch tag=$tag dirty=$dirty ci=$ci"
}

cmd_verify() {
  local v="${1:-$(version)}" pkg latest
  printf 'agoralar %s: %s\n' "$v" \
    "$(curl -s -o /dev/null -w '%{http_code}' -m 15 "https://pypi.org/pypi/agoralar/$v/json")"
  local token
  token="$(curl -s -m 15 "https://ghcr.io/token?scope=repository:authorlarciss/agoralar:pull" \
           | "$PY" -c 'import sys,json;print(json.load(sys.stdin)["token"])' 2>/dev/null)"
  if [ -n "${token:-}" ]; then
    printf 'ghcr %s: %s\n' "$v" \
      "$(curl -s -m 15 -H "Authorization: Bearer $token" \
        "https://ghcr.io/v2/authorlarciss/agoralar/tags/list" \
        | "$PY" -c "import sys,json;print('yes' if '$v' in json.load(sys.stdin).get('tags',[]) else 'no')" 2>/dev/null)"
  fi
  # Остальные пакеты живут своими версиями: показываем, что в индексе.
  for pkg in axislar-core axislar-contract agoralar-ui \
             agoralar-store-json agoralar-store-sqlite \
             agoralar-source-filesystem agoralar-source-markdown \
             agoralar-source-sql agoralar-source-http; do
    latest="$(curl -s -m 10 "https://pypi.org/pypi/$pkg/json" \
              | "$PY" -c 'import sys,json;print(json.load(sys.stdin)["info"]["version"])' 2>/dev/null)"
    printf '%s: %s\n' "$pkg" "${latest:-?}"
  done
}

cmd_gate() {
  local log rc
  log="$(mktemp)"
  make check >"$log" 2>&1
  rc=$?
  local summary
  summary="$(grep -E "passed" "$log" | tail -1)"
  printf '%s %s\n' "$(date -u '+%Y-%m-%dT%H:%MZ')" "$summary" > .dsh/last-gate.txt 2>/dev/null || true
  if [ $rc -eq 0 ]; then
    grep -E "passed|TOTAL" "$log" | tail -2
  else
    grep -E "error:|Error|FAILED|BROKEN" "$log" | head -10
    echo "gate: FAILED (полный лог: $log)"
  fi
  return $rc
}

cmd_release() {
  local v="${1:?нужна версия X.Y.Z}"
  local file="nu/mu/public/__init__.py"
  CURRENT="$(version)" NEW="$v" "$PY" - <<'PY'
import os, pathlib
path = pathlib.Path("nu/mu/public/__init__.py")
text = path.read_text(encoding="utf-8")
old = f'__version__ = "{os.environ["CURRENT"]}"'
new = f'__version__ = "{os.environ["NEW"]}"'
if old not in text:
    raise SystemExit(f"не найдено: {old}")
path.write_text(text.replace(old, new, 1), encoding="utf-8")
PY
  git add -A
  git commit -q -m "chore: релиз $v" || true
  git tag -a "v$v" -m "$v"
  git branch -f omega HEAD
  GIT_SSH_COMMAND='ssh -F /dev/null' git push -q origin HEAD omega "refs/tags/v$v" || {
    echo "release: push failed"; return 1; }
  echo "release: v$v запушен; дальше: scripts/agent.sh watch v$v"
}

cmd_watch() {
  local tag="${1:?нужен тег, например v0.69.1}"
  local timeout="${2:-360}" rid
  sleep 20
  rid="$(gh run list --limit 10 --json databaseId,headBranch \
        -q ".[] | select(.headBranch==\"$tag\") | .databaseId" | head -1)"
  if [ -z "$rid" ]; then echo "watch: запуск для $tag не найден"; return 1; fi
  timeout "$timeout" gh run watch "$rid" --exit-status --interval 20 >/tmp/watch.log 2>&1
  local rc=$?
  if [ $rc -eq 0 ]; then echo "watch $tag: success"; else
    gh run view "$rid" --json jobs -q '.jobs[] | "\(.name): \(.conclusion)"' 2>/dev/null \
      | grep -v success || true
  fi
  return $rc
}

case "${1:-}" in
  status) cmd_status ;;
  verify) shift; cmd_verify "$@" ;;
  gate) cmd_gate ;;
  release) shift; cmd_release "$@" ;;
  watch) shift; cmd_watch "$@" ;;
  *) sed -n '2,12p' "$0"; exit 2 ;;
esac
