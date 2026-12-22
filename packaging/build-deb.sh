#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
dest=$(mktemp -d)
trap 'rm -rf "$dest"' EXIT
pkg="$dest/usr/lib/python3/dist-packages/top2048"
mkdir -p "$pkg" "$dest/DEBIAN" "$dest/usr/bin" "$dest/usr/share/doc/top2048-linux" dist
cp top2048/*.py top2048/profiles.sql top2048/starter.db "$pkg/"
install -Dm644 packaging/70-top2048.rules "$dest/usr/lib/udev/rules.d/70-top2048.rules"
install -Dm644 packaging/top2048.desktop "$dest/usr/share/applications/top2048.desktop"
install -Dm644 packaging/top2048.svg "$dest/usr/share/icons/hicolor/scalable/apps/top2048.svg"
cp LICENSE "$dest/usr/share/doc/top2048-linux/copyright"
cp README.md "$dest/usr/share/doc/top2048-linux/"
for entry in top2048 top2048-gui; do
    module=top2048
    if [ "$entry" = top2048-gui ]; then module="top2048 gui"; fi
    printf '#!/bin/sh\nexec /usr/bin/python3 -I -m %s "$@"\n' "$module" > "$dest/usr/bin/$entry"
    chmod 755 "$dest/usr/bin/$entry"
done
cat > "$dest/DEBIAN/control" <<'EOF'
Package: top2048-linux
Version: 0.1.0~beta2
Section: electronics
Priority: optional
Architecture: all
Maintainer: F8EHO <f8eho@users.noreply.github.com>
Depends: python3 (>= 3.10), python3-usb, libusb-1.0-0, python3-pyside6.qtwidgets, udev
Description: TOP2048-Linux USB programmer, Qt interface and command line
 Import your own TopWin resources before using the programmer.
EOF
chmod 755 "$dest"
dpkg-deb --root-owner-group --build "$dest" dist/top2048-linux_0.1.0.beta2_all.deb
