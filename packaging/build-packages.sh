#!/usr/bin/env bash
#
# Собирает .deb и .rpm пакеты из уже собранного дерева Engauge.
#
# Предполагается, что перед запуском выполнено:
#   qmake6 engauge.pro CONFIG+=log4cpp_null
#   make
#   (cd help && ./build.bash)   # необязательно, пакет соберётся и без справки
#
# Использование: build-packages.sh <version> <deb-arch>
#   version  версия пакета, например 12.2.3 (без дефисов)
#   deb-arch архитектура Debian: amd64, arm64, i386, ...
set -euo pipefail

VERSION="${1:?usage: build-packages.sh <version> <deb-arch> [deb|both]}"
DEB_ARCH="${2:-amd64}"
FORMAT="${3:-both}"

case "$DEB_ARCH" in
  amd64) RPM_ARCH=x86_64 ;;
  arm64) RPM_ARCH=aarch64 ;;
  i386)  RPM_ARCH=i686 ;;
  *)     RPM_ARCH="$DEB_ARCH" ;;
esac

PKG=engauge-digitizer
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

STAGE="$(mktemp -d)"
OUT="$ROOT/artifacts"
mkdir -p "$OUT"

cleanup() { rm -rf "$STAGE"; }
trap cleanup EXIT

# --- Раскладка файлов ---------------------------------------------------------
mkdir -p "$STAGE/usr/bin"
mkdir -p "$STAGE/usr/share/applications"
mkdir -p "$STAGE/usr/share/icons/hicolor/scalable/apps"
mkdir -p "$STAGE/usr/share/doc/$PKG"
mkdir -p "$STAGE/DEBIAN"

install -m 0755 bin/Engauge "$STAGE/usr/bin/engauge"

sed -e 's|^Exec=.*|Exec=engauge %F|' \
    -e 's|^TryExec=.*|TryExec=engauge|' \
    dev/engauge-digitizer.desktop > "$STAGE/usr/share/applications/engauge-digitizer.desktop"

cp src/img/engauge-digitizer.svg "$STAGE/usr/share/icons/hicolor/scalable/apps/engauge-digitizer.svg"
cp LICENSE "$STAGE/usr/share/doc/$PKG/copyright"

if [ -f bin/documentation/engauge.qhc ]; then
  cp bin/documentation/engauge.qhc "$STAGE/usr/share/doc/$PKG/"
  cp bin/documentation/engauge.qch "$STAGE/usr/share/doc/$PKG/"
fi

# Переводы (engauge_*.qm), генерируются lrelease при сборке
if compgen -G "translations/*.qm" > /dev/null; then
  mkdir -p "$STAGE/usr/share/$PKG/translations"
  cp translations/*.qm "$STAGE/usr/share/$PKG/translations/"
fi

# --- .deb ---------------------------------------------------------------------
# Зависимости вычисляются автоматически из бинарника через dpkg-shlibdeps.
# Ему нужен debian/control, поэтому создаём временный. При неудаче — полный запасной список.
DEPENDS=""
if command -v dpkg-shlibdeps >/dev/null 2>&1; then
  SHLIB_TMP="$(mktemp -d)"
  mkdir -p "$SHLIB_TMP/debian"
  printf 'Source: %s\nPackage: %s\nArchitecture: %s\nDepends: ${shlibs:Depends}\n' "$PKG" "$PKG" "$DEB_ARCH" > "$SHLIB_TMP/debian/control"
  SHLIB_OUT="$(cd "$SHLIB_TMP" && dpkg-shlibdeps -O "$STAGE/usr/bin/engauge" 2>/dev/null || true)"
  rm -rf "$SHLIB_TMP"
  DEPENDS="$(printf '%s\n' "$SHLIB_OUT" | sed -n 's/^shlibs:Depends=//p')"
fi
if [ -z "$DEPENDS" ]; then
  DEPENDS="libc6, libstdc++6, libfftw3-double3, libqt6core6t64, libqt6gui6t64, libqt6widgets6t64, libqt6printsupport6t64, libqt6xml6t64, libqt6network6t64, libqt6dbus6t64, libqt6help6t64"
fi

cat > "$STAGE/DEBIAN/control" <<EOF
Package: $PKG
Version: $VERSION
Section: graphics
Priority: optional
Architecture: $DEB_ARCH
Depends: $DEPENDS
Maintainer: Engauge Digitizer Maintainers <noreply@example.com>
Description: interactively extract data points from images of graphs
 Engauge Digitizer converts an image file showing a graph or map into
 numbers. The image file can come from a scanner, digital camera or
 screenshot. The numbers can be read on the screen, and written or
 copied to a spreadsheet.
EOF

dpkg-deb --build --root-owner-group "$STAGE" "$OUT/${PKG}_${VERSION}_${DEB_ARCH}.deb"

# --- .rpm ---------------------------------------------------------------------
if [ "$FORMAT" != "deb" ]; then
  # Убираем deb-специфичную папку, иначе rpmbuild посчитает /DEBIAN/control «неупакованным файлом»
  rm -rf "$STAGE/DEBIAN"

RPM_TOPDIR="$HOME/rpmbuild"
mkdir -p "$RPM_TOPDIR"/{BUILD,BUILDROOT,RPMS,SOURCES,SPECS,SRPMS}

SPEC="$RPM_TOPDIR/SPECS/$PKG.spec"
cat > "$SPEC" <<EOF
%global debug_package %{nil}

Name:           $PKG
Version:        $VERSION
Release:        1
Summary:        Interactively extract data points from images of graphs
License:        GPL-2.0-or-later
URL:            https://github.com/akhuettel/engauge-digitizer
BuildArch:      $RPM_ARCH

%description
Engauge Digitizer converts an image file showing a graph or map into
numbers. The image file can come from a scanner, digital camera or
screenshot. The numbers can be read on the screen, and written or
copied to a spreadsheet.

%files
/usr/bin/engauge
/usr/share/applications/engauge-digitizer.desktop
/usr/share/icons/hicolor/scalable/apps/engauge-digitizer.svg
/usr/share/doc/$PKG/copyright
EOF

# Файлы справки опциональны.
if [ -f "$STAGE/usr/share/doc/$PKG/engauge.qhc" ]; then
  cat >> "$SPEC" <<EOF
/usr/share/doc/$PKG/engauge.qhc
/usr/share/doc/$PKG/engauge.qch
EOF
fi

# Переводы опциональны.
if compgen -G "$STAGE/usr/share/$PKG/translations/*.qm" > /dev/null; then
  cat >> "$SPEC" <<EOF
/usr/share/$PKG/translations
EOF
fi

rpmbuild -bb "$SPEC" \
  --define "_topdir $RPM_TOPDIR" \
  --buildroot "$STAGE"

cp "$RPM_TOPDIR"/RPMS/*/*.rpm "$OUT/"
fi

echo "Packages written to $OUT"
ls -l "$OUT"
