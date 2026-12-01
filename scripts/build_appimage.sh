#!/usr/bin/env bash
# Собрать AppImage из переносимого архива (D1).
#
#   scripts/build_appimage.sh                     — из dist/ собранной версии
#   VERSION=0.84.2 BUNDLE=dist/…tar.zst OUT=dist scripts/build_appimage.sh
#
# Источник — не PyPI, а уже проверенный `agoralar-$VERSION-linux.tar.zst`:
# один источник правды, который к этому моменту прошёл самопроверку
# `build_bundle.sh`. AppImage только упаковывает его в squashfs.
#
# В конце — самопроверка: AppImage распаковывается в другой каталог
# (`--appimage-extract`, без FUSE) и `AppRun` прогоняет `--help` и
# `plugins list`. Как и с архивом, проверять надо артефакт, а не job.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

VERSION="${VERSION:-$(.venv/bin/python -c 'import nu; print(nu.__version__)' 2>/dev/null || echo 0.0.0)}"
OUT="${OUT:-dist}"
BUNDLE="${BUNDLE:-$OUT/agoralar-$VERSION-linux.tar.zst}"
ASSETS="$ROOT/omega/appimage"
NAME="agoralar-$VERSION-x86_64.AppImage"
APPIMAGETOOL="${APPIMAGETOOL:-}"

[ -f "$BUNDLE" ] || { echo "appimage: нет архива $BUNDLE (сначала build_bundle.sh)" >&2; exit 1; }

work="$(mktemp -d)"
check_dir="$(mktemp -d)"
trap 'rm -rf "$work" "$check_dir"' EXIT

if [ -z "$APPIMAGETOOL" ]; then
  cache="${XDG_CACHE_HOME:-$HOME/.cache}/agoralar"
  mkdir -p "$cache"
  APPIMAGETOOL="$cache/appimagetool-x86_64.AppImage"
  if [ ! -x "$APPIMAGETOOL" ]; then
    echo "appimage: скачиваю appimagetool"
    curl -fsSL --retry 3 -o "$APPIMAGETOOL.tmp" \
      https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage
    chmod 755 "$APPIMAGETOOL.tmp"
    mv "$APPIMAGETOOL.tmp" "$APPIMAGETOOL"
  fi
fi

appdir="$work/AppDir"
mkdir -p "$appdir/usr/share" "$appdir/usr/bin" \
  "$appdir/usr/share/icons/hicolor/256x256/apps" \
  "$appdir/usr/share/icons/hicolor/scalable/apps"
echo "appimage: $NAME из $BUNDLE"
tar --zstd -xf "$BUNDLE" -C "$appdir/usr/share"

cat > "$appdir/AppRun" <<'APPRUN'
#!/bin/sh
# AppRun: запуск продукта из встроенного Python внутри AppDir.
set -e
if [ -n "${APPDIR:-}" ]; then
  here="$APPDIR"
else
  here="$(CDPATH= cd -- "$(dirname -- "$(readlink -f -- "$0")")" && pwd)"
fi
exec "$here/usr/share/agoralar-$AGORALAR_VERSION/bin/agoralar" "$@"
APPRUN
chmod 755 "$appdir/AppRun"

# Версия подставляется в AppRun, чтобы не зависеть от имени каталога.
sed -i "s/\\\$AGORALAR_VERSION/${VERSION}/" "$appdir/AppRun"

ln -sfn "../share/agoralar-$VERSION/bin/agoralar" "$appdir/usr/bin/agoralar"
cp "$ASSETS/agoralar.desktop" "$appdir/"
chmod 644 "$appdir/agoralar.desktop"
# .DirIcon обязан быть PNG: менеджеры файлов не умеют читать SVG.
cp "$ASSETS/agoralar.png" "$appdir/agoralar.png"
chmod 644 "$appdir/agoralar.png"
cp "$ASSETS/agoralar.png" "$appdir/usr/share/icons/hicolor/256x256/apps/agoralar.png"
cp "$ASSETS/agoralar.svg" "$appdir/usr/share/icons/hicolor/scalable/apps/agoralar.svg"
chmod 644 "$appdir/usr/share/icons/hicolor/scalable/apps/agoralar.svg"

mkdir -p "$OUT"
rm -f "$OUT/$NAME"
ARCH=x86_64 "$APPIMAGETOOL" --appimage-extract-and-run --no-appstream \
  "$appdir" "$OUT/$NAME" >/dev/null

# Самопроверка: другой каталог, без FUSE.
case "$OUT" in
  /*) image="$OUT/$NAME" ;;
  *) image="$ROOT/$OUT/$NAME" ;;
esac
[ -x "$image" ] || { echo "appimage: $NAME не исполняемый" >&2; exit 1; }
(cd "$check_dir" && "$image" --appimage-extract >/dev/null)
run="$check_dir/squashfs-root/AppRun"
help_text="$("$run" --help)"
case "$help_text" in
  *"usage: agoralar"*) ;;
  *) echo "appimage: AppRun --help не отвечает" >&2; exit 1 ;;
esac
plugins="$("$run" plugins list)"
case "$plugins" in
  *filesystem*json*) ;;
  *) echo "appimage: плагины не видны: $plugins" >&2; exit 1 ;;
esac
size="$(stat -c %s "$image")"
echo "готово: $OUT/$NAME ($size Б; проверено: --appimage-extract, AppRun --help, plugins list)"
