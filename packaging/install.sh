#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"

mkdir -p "$ICON_DIR" "$APP_DIR"
cp "$REPO_DIR/anidm/data/icons/com.saka.anidm.svg" "$ICON_DIR/com.saka.anidm.svg"
sed "s|/home/saka-p/Projects/anidm|$REPO_DIR|g" "$REPO_DIR/com.saka.anidm.desktop" > "$APP_DIR/com.saka.anidm.desktop"

if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -t "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor" || true
fi

echo "Installed Ani-dm icon and desktop entry pointing to $REPO_DIR"
