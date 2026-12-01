# Упаковка для Linux (D1)

Пакет ставится без системного Python: внутрь кладётся
`python-build-standalone`, venv и зависимости из PyPI.

## Состав

- `agoralar-<версия>-linux.tar.zst` — каталог `agoralar-<версия>/` с
  `bin/agoralar`, `bin/agoralar-ui` и встроенным Python;
- `PKGBUILD` — рецепт `agoralar-bin` для Arch: распаковывает архив в
  `/opt/agoralar` и кладёт симлинки в `/usr/bin`;
- AppImage — тот же архив, упакованный в один исполняемый файл.

## Порядок публикации

1. Тег `vX.Y.Z` в AgoraLar → CI собирает архив и AppImage, прикладывает к
   релизу GitHub.
2. Arch: `makepkg -si` из `packaging/PKGBUILD` (локальная проверка) или
   публикация в AUR: `git clone ssh://aur@aur.archlinux.org/agoralar-bin.git`,
   положить `PKGBUILD` и `SRCINFO` (`makepkg --printsrcinfo > .SRCINFO`), push.
3. AppImage — в тот же релиз, установка без пакетного менеджера.

## Ограничения

- Регистрация в AUR периодически закрыта (внешнее ограничение): PKGBUILD и
  архив к этому готовы, публикация — пять минут, когда регистрация откроется.
- `sha256sums` в PKGBUILD заполняются после первой сборки артефакта
  (`sha256sum` файла из релиза), сейчас `SKIP` — так нельзя публиковать.
