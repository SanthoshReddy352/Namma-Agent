#!/usr/bin/env bash
# Phase 24.4 (Lab: cloud browser) without Docker, for a small server such as a 1 GB VPS.
# Runs Playwright's Chromium headless shell with its debugging port on 127.0.0.1 only.
#
# One-time setup, as the agent's service user (see namma-cloud-browser.service):
#   /opt/namma-agent/.venv/bin/pip install playwright
#   /opt/namma-agent/.venv/bin/python -m playwright install --only-shell chromium
#   sudo /opt/namma-agent/.venv/bin/python -m playwright install-deps chromium
#
# The debugging port controls the browser and every site it is signed in to: never bind it
# to anything but 127.0.0.1, open it in a firewall, or proxy it.
set -euo pipefail

PORT="${NAMMA_CLOUD_BROWSER_PORT:-9222}"
PROFILE="${NAMMA_CLOUD_BROWSER_PROFILE:-/opt/namma-agent/data/cloud-browser-profile}"
CACHE="${PLAYWRIGHT_BROWSERS_PATH:-$HOME/.cache/ms-playwright}"

# Newer Playwright: chrome-headless-shell-linux64/chrome-headless-shell; older: chrome-linux/headless_shell.
BIN="$(ls -d "$CACHE"/chromium_headless_shell-*/chrome-*/chrome-headless-shell "$CACHE"/chromium_headless_shell-*/chrome-*/headless_shell 2>/dev/null | sort -V | tail -1 || true)"
if [ -z "$BIN" ]; then
  echo "No Chromium headless shell under $CACHE. Install it: python -m playwright install --only-shell chromium" >&2
  exit 1
fi
mkdir -p "$PROFILE"

exec "$BIN" \
  --remote-debugging-address=127.0.0.1 \
  --remote-debugging-port="$PORT" \
  --user-data-dir="$PROFILE" \
  --window-size=1280,800 \
  --no-first-run \
  --disable-dev-shm-usage \
  --renderer-process-limit=2 \
  about:blank
