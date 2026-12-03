#!/usr/bin/env bash
# Собрать переносимый архив с встроенным Python (D1).
#
#   scripts/build_bundle.sh                  — из текущей версии и PyPI
#   VERSION=0.81.1 OUT=dist scripts/build_bundle.sh
#
# Внутрь кладётся python-build-standalone и `agoralar[ui]` из PyPI:
# пакет не зависит от системного Python и системных библиотек.
#
# venv не используется намеренно: `python -m venv` зашивает в
# `venv/bin/*` и `pyvenv.cfg` абсолютные пути сборочного каталога, и после
# распаковки в другое место архив не стартует (`bad interpreter`). Именно
# так вышел 0.84.1. Вместо venv — `pip install --target lib/`, обёртки в
# `bin/` зовут встроенный интерпретатор с `PYTHONPATH=lib`.
#
# В конце скрипт проверяет то, что собрал: распаковывает архив в другой
# каталог и запускает обёртки. Проверка встроена в сборку, а не в CI, чтобы
# её нельзя было забыть.
set -euo pipefail

VERSION="${VERSION:-$(.venv/bin/python -c 'import nu; print(nu.__version__)' 2>/dev/null || echo 0.0.0)}"
OUT="${OUT:-dist}"
ARCH="${ARCH:-x86_64}"
PY_VERSION="${PY_VERSION:-3.13.18}"
PY_RELEASE="${PY_RELEASE:-20261124}"
NAME="agoralar-$VERSION"

mkdir -p "$OUT"
work="$(mktemp -d)"
check_dir="$(mktemp -d)"
trap 'rm -rf "$work" "$check_dir"' EXIT

stage="$work/$NAME"
mkdir -p "$stage"
echo "bundle: $NAME (python $PY_VERSION)"

python_url="https://github.com/astral-sh/python-build-standalone/releases/download/$PY_RELEASE/cpython-$PY_VERSION+$PY_RELEASE-$ARCH-unknown-linux-gnu-install_only.tar.gz"
curl -fsSL "$python_url" | tar -xz -C "$work"
mv "$work/python" "$stage/python"

install_package() {
  "$stage/python/bin/python3" -m pip install -q --disable-pip-version-check \
    --no-cache-dir --no-warn-script-location --target "$stage/lib" "agoralar[ui]==$VERSION" "$@"
}
# Основной путь — PyPI, как у пользователя. Если simple-индекс PyPI ещё не
# отдал версию (CDN отстаёт), берём те же колёса из dist-артефакта job'а:
# артефакт собран из этого же коммита, подмена источника видна в логе.
if ! install_package; then
  if [ -n "${WHEELHOUSE:-}" ] && [ -d "$WHEELHOUSE" ]; then
    echo "bundle: PyPI не отдал $VERSION, ставлю из $WHEELHOUSE"
    install_package --no-index --find-links "$WHEELHOUSE"
  else
    echo "bundle: не удалось поставить agoralar==$VERSION" >&2
    exit 1
  fi
fi
# Скрипты от pip содержат абсолютный shebang сборочного каталога; их заменяют
# обёртки ниже, поэтому каталог не тащим в архив.
rm -rf "$stage/lib/bin"

install -dm755 "$stage/bin"
write_wrapper() {
  local tool="$1" module="$2"
  cat > "$stage/bin/$tool" <<WRAP
#!/bin/sh
# $tool: встроенный Python и пакеты из lib/ (архив переносим).
here=\$(CDPATH= cd -- "\$(dirname -- "\$0")/.." && pwd)
PYTHONPATH="\$here/lib\${PYTHONPATH:+:\$PYTHONPATH}" \\
  exec "\$here/python/bin/python3" -c 'import sys; sys.argv[0] = "$tool"; from $module import main; sys.exit(main())' "\$@"
WRAP
  chmod 755 "$stage/bin/$tool"
}
write_wrapper agoralar agoralar.main
write_wrapper agoralar-ui agoralar_ui.__main__
cp LICENSE "$stage/" 2>/dev/null || true

tar --zstd -cf "$OUT/$NAME-linux.tar.zst" -C "$work" "$NAME"

# Проверка собранного: другой каталог, никаких venv, обёртки стартуют.
tar --zstd -xf "$OUT/$NAME-linux.tar.zst" -C "$check_dir"
run="$check_dir/$NAME/bin/agoralar"
if [ -e "$check_dir/$NAME/venv" ]; then
  echo "bundle: в архиве остался venv (абсолютные пути)" >&2
  exit 1
fi
help_text="$("$run" --help)"
case "$help_text" in
  *"usage: agoralar"*) ;;
  *) echo "bundle: bin/agoralar --help не отвечает" >&2; exit 1 ;;
esac
plugins="$("$run" plugins list)"
case "$plugins" in
  *filesystem*json*) ;;
  *) echo "bundle: плагины не видны: $plugins" >&2; exit 1 ;;
esac
echo "готово: $OUT/$NAME-linux.tar.zst (проверено: --help, plugins list)"
