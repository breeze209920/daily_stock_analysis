#!/usr/bin/env bash
set -euo pipefail

ROOT="${CRAWL4AI_APP_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
PYTHON="${CRAWL4AI_PYTHON:-$ROOT/.venv/bin/python}"
RUNTIME_DIR="${CRAWL4AI_MODULE_PATH:-/root/crawl4ai_runtime/site-packages}"
BROWSERS_DIR="${CRAWL4AI_BROWSERS_PATH:-/root/.cache/ms-playwright}"
INDEX_URL="${CRAWL4AI_INDEX_URL:-https://pypi.org/simple}"

mkdir -p "$RUNTIME_DIR" "$BROWSERS_DIR"
"$PYTHON" -m pip install --upgrade --target "$RUNTIME_DIR" \
  --index-url "$INDEX_URL" \
  -r "$ROOT/requirements-crawl4ai.txt"
PYTHONPATH="$RUNTIME_DIR${PYTHONPATH:+:$PYTHONPATH}" \
PLAYWRIGHT_BROWSERS_PATH="$BROWSERS_DIR" \
"$PYTHON" -m playwright install chromium

echo "Crawl4AI runtime installed"
echo "CRAWL4AI_MODULE_PATH=$RUNTIME_DIR"
echo "CRAWL4AI_BROWSERS_PATH=$BROWSERS_DIR"
