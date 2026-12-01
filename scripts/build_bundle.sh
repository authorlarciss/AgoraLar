#!/usr/bin/env bash
# Собрать переносимый архив с встроенным Python (D1).
#
#   scripts/build_bundle.sh            — из текущей версии и PyPI
#   VERSION=0.81.1 OUT=dist scripts/build_bundle.sh
#
# Внутрь кладётся python-build-standalone, venv и `agoralar[ui]` из PyPI:
# пакет не зависит от системного Python и системных библиотек.
set -euo pipefail

VERSION="${VERSION:-$(.venv/bin/python -c 'import nu; print(nu.__version__)' 2>/dev/null || echo 0.0.0)}"
OUT="${OUT:-dist}"
ARCH="${ARCH:-x86_64}"
PY_VERSION="${PY_VERSION:-3.13.18}"
PY_RELEASE="${PY_RELEASE:-20261124}"
NAME="agoralar-$VERSION"
ROOT="$(pwd)"

mkdir -p "$OUT"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

echo "bundle: $NAME (python $PY_VERSION)"
python_url="https://github.com/astral-sh/python-build-standalone/releases/download/$PY_RELEASE/cpython-$PY_VERSION+$PY_RELEASE-$ARCH-unknown-linux-gnu-install_only.tar.gz"
curl -fsSL "$python_url" | tar -xz -C "$work"
mkdir -p "$work/$NAME"
mv "$work/python" "$work/$NAME/python"
"$work/$NAME/python/bin/python3" -m venv "$work/$NAME/venv" >/dev/null
"$work/$NAME/venv/bin/pip" install -q --upgrade pip >/dev/null
"$work/$NAME/venv/bin/pip" install -q "agoralar[ui]==$VERSION"
install -dm755 "$work/$NAME/bin"
for tool in agoralar agoralar-ui; do
  cat > "$work/$NAME/bin/$tool" <<WRAP
#!/bin/sh
here=\$(CDPATH= cd -- "\$(dirname -- "\$0")/.." && pwd)
exec "\$here/venv/bin/$tool" "\$@"
WRAP
  chmod 755 "$work/$NAME/bin/$tool"
done
cp LICENSE "$work/$NAME/" 2>/dev/null || true

tar --zstd -cf "$OUT/$NAME-linux.tar.zst" -C "$work" "$NAME"
echo "готово: $OUT/$NAME-linux.tar.zst"
