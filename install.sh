#!/usr/bin/env bash
set -euo pipefail

echo "[muse-hub] Setting up Python virtual environment..."
PYTHON_BIN="${PYTHON_BIN:-python3}"
"$PYTHON_BIN" -m venv .venv
source .venv/bin/activate

echo "[muse-hub] Installing muse-hub-mcp..."
pip install --upgrade pip >/dev/null
pip install -e .

# Use installed Google Chrome if available; otherwise install Playwright Chromium
if command -v google-chrome >/dev/null 2>&1 || command -v google-chrome-stable >/dev/null 2>&1; then
    echo "[muse-hub] Detected installed Google Chrome."
else
    echo "[muse-hub] Google Chrome not found. Installing Playwright Chromium..."
    playwright install chromium
fi

echo ""
echo "[muse-hub] Ready! Try:"
echo "  source .venv/bin/activate"
echo "  muse-hub account add acc1 --label 'Muse 1' --role 'Researcher'"
echo "  muse-hub account login acc1"
echo "  muse-hub serve --transport http --port 8765"
