#!/usr/bin/env bash
# Builds dist/SCMineLink-x86_64.AppImage (one file that runs on most Linux distros). See docs/linux.md.
#
# Needs: python3 (3.10+) with venv and tkinter (Debian/Ubuntu: sudo apt install python3-venv python3-tk),
#        curl, and either FUSE or APPIMAGE_EXTRACT_AND_RUN=1 for appimagetool.
# GitHub builds this on every release (.github/workflows/linux.yml), so most people never need to.
set -euo pipefail
cd "$(dirname "$0")/../.."
ROOT="$(pwd)"
PY="${PYTHON:-python3}"
VERSION="$("$PY" -c 'import re; print(re.search(r"__version__ = \"([^\"]+)\"", open("app/__init__.py").read()).group(1))')"
echo "== SC MineLink $VERSION"

"$PY" -m venv .venv-linux
# shellcheck disable=SC1091
. .venv-linux/bin/activate
python -m pip install --quiet --upgrade pip
python -m pip install --quiet -r requirements.txt pyinstaller

echo "== tests"
python -m unittest discover -s tests -t . -q

echo "== PyInstaller"
rm -rf build/linux dist/SCMineLink dist/SCMineLink-x86_64.AppImage
python -m PyInstaller --noconfirm --clean --onedir --windowed --name SCMineLink \
  --workpath build/linux --distpath build/linux/dist --specpath build/linux \
  --add-data "$ROOT/app/static:app/static" \
  --add-data "$ROOT/app/data:app/data" \
  --add-data "$ROOT/LICENSE:." --add-data "$ROOT/NOTICE:." --add-data "$ROOT/THIRD-PARTY-NOTICES.md:." \
  --hidden-import psutil --hidden-import mss --hidden-import websocket \
  run.py

echo "== AppDir"
APPDIR=build/linux/AppDir
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/bin" "$APPDIR/usr/share/icons/hicolor/256x256/apps" "$APPDIR/usr/share/applications"
cp -a build/linux/dist/SCMineLink/. "$APPDIR/usr/bin/"
cp branding/sc-minelink-256.png "$APPDIR/sc-minelink.png"
cp branding/sc-minelink-256.png "$APPDIR/usr/share/icons/hicolor/256x256/apps/sc-minelink.png"
cp packaging/linux/sc-minelink.desktop "$APPDIR/sc-minelink.desktop"
cp packaging/linux/sc-minelink.desktop "$APPDIR/usr/share/applications/sc-minelink.desktop"
cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/bin/SCMineLink" "$@"
EOF
chmod +x "$APPDIR/AppRun"

echo "== appimagetool"
TOOL=build/linux/appimagetool-x86_64.AppImage
if [ ! -x "$TOOL" ]; then
  curl -fsSL -o "$TOOL" https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage
  chmod +x "$TOOL"
fi
mkdir -p dist
ARCH=x86_64 VERSION="$VERSION" "$TOOL" --no-appstream "$APPDIR" dist/SCMineLink-x86_64.AppImage
echo "== built dist/SCMineLink-x86_64.AppImage"
