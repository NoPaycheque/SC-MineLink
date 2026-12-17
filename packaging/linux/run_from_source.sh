#!/usr/bin/env bash
# Run SC MineLink straight from the source code (no AppImage). See docs/linux.md.
#   ./packaging/linux/run_from_source.sh            set up (first time) and start
#   ./packaging/linux/run_from_source.sh --menu     also add "SC MineLink" to your applications menu
# Needs python3 (3.10+) with venv and tkinter. Debian/Ubuntu: sudo apt install python3-venv python3-tk
#   Fedora: sudo dnf install python3-tkinter     Arch: sudo pacman -S tk
set -euo pipefail
cd "$(dirname "$0")/../.."
ROOT="$(pwd)"
PY="${PYTHON:-python3}"

if ! "$PY" -c "import tkinter" 2>/dev/null; then
  echo "Python's tkinter is missing - install it first (see the top of this script)." >&2
  exit 1
fi
if [ ! -x .venv-linux/bin/python ]; then
  echo "== first run: setting up .venv-linux"
  "$PY" -m venv .venv-linux
fi
.venv-linux/bin/python -m pip install --quiet --upgrade pip
.venv-linux/bin/python -m pip install --quiet -r requirements.txt

if [ "${1:-}" = "--menu" ]; then
  shift
  APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
  ICONS="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/256x256/apps"
  mkdir -p "$APPS" "$ICONS"
  cp branding/sc-minelink-256.png "$ICONS/sc-minelink.png"
  sed "s|^Exec=.*|Exec=\"$ROOT/packaging/linux/run_from_source.sh\"|" packaging/linux/sc-minelink.desktop > "$APPS/sc-minelink.desktop"
  echo "== added SC MineLink to your applications menu"
fi

exec .venv-linux/bin/python run.py "$@"
