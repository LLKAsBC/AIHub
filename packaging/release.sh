#!/usr/bin/env bash
# Build versioned Linux AppImage into release/AIHub-<VERSION>-x86_64.AppImage
# Usage: bash packaging/release.sh [VERSION]   (default: 1.0)
set -euo pipefail

VERSION="${1:-1.0}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

mkdir -p build release

if [ ! -x "build/runtime-x86_64" ]; then
  echo "Downloading AppImage type2-runtime..."
  curl -fSL --retry 3 -o build/runtime-x86_64 \
    "https://github.com/AppImage/type2-runtime/releases/download/continuous/runtime-x86_64"
  chmod +x build/runtime-x86_64
fi

.venv/bin/pyinstaller \
  --noconfirm \
  --onedir \
  --name AIHub \
  --add-data "settings.toml:." \
  --add-data "packages.json:." \
  --add-data "assets/icons:assets/icons" \
  --collect-submodules uvicorn \
  --collect-data mcp \
  --hidden-import socksio \
  --hidden-import workflows \
  --hidden-import studio \
  --hidden-import voice_track \
  --hidden-import cards_ui \
  --hidden-import chat_pro \
  --hidden-import image_graph \
  --exclude-module PyQt5 \
  --exclude-module tkinter \
  --exclude-module numpy.tests \
  --exclude-module pytest \
  launch.py

OUT="release/AIHub-${VERSION}-x86_64.AppImage"
.venv/bin/python packaging/linux.py dist/AIHub build/runtime-x86_64 "$OUT"
echo "Release ready: $ROOT/$OUT"
