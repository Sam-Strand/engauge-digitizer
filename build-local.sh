#!/usr/bin/env bash
#
# Локальная сборка Engauge без GitHub Actions.
#
# Использование:
#   ./build-local.sh                 полная сборка + пакеты (deb/rpm)
#   ./build-local.sh build           только компиляция + генерация переводов (быстро, для правок)
#   ./build-local.sh package [VER]   только пакеты (после build)
#
# Требует один раз установить зависимости:
#   sudo apt install -y build-essential git qt6-base-dev qt6-tools-dev \
#       libfftw3-dev qt6-documentation-tools qt6-l10n-tools dpkg-dev
set -euo pipefail

MODE="${1:-all}"
VERSION="${2:-}"

# lrelease и qhelpgenerator в Debian лежат вне PATH
export PATH="/usr/lib/qt6/bin:/usr/lib/qt6/libexec:$PATH"

build() {
  qmake6 engauge.pro CONFIG+=log4cpp_null
  make -j"$(nproc)"
  lrelease translations/*.ts
  # Для запуска из bin/ кладём переводы рядом с бинарником
  mkdir -p bin/translations
  cp translations/*.qm bin/translations/ 2>/dev/null || true
}

build_help() {
  (cd help && ./build.bash)
}

package() {
  local ver="$VERSION"
  if [ -z "$ver" ]; then
    # Версия пакета от последнего тега v* + SHA: например 0.1.3.2.g6005795
    ver="$(git describe --tags --match 'v*' --always 2>/dev/null || echo v0.0.0)"
    ver="${ver#v}"
    ver="${ver//-/.}"
  fi
  bash packaging/build-packages.sh "$ver" amd64 deb
}

case "$MODE" in
  build)
    build
    ;;
  package)
    package
    ;;
  all|"")
    build
    build_help
    package
    ;;
  *)
    echo "usage: $0 [build|package|all] [version]" >&2
    exit 1
    ;;
esac

echo "Готово: artifacts/"
