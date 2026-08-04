#!/usr/bin/env bash
# Launch the browser the assistant reads, on the virtual display, with the
# DevTools port open for the Playwright MCP server.
set -euo pipefail

# Wait for Xvfb — supervisor starts programs in priority order but does not wait.
for _ in $(seq 1 120); do
    if xdpyinfo -display "${DISPLAY}" >/dev/null 2>&1; then
        break
    fi
    sleep 0.5
done

if ! xdpyinfo -display "${DISPLAY}" >/dev/null 2>&1; then
    echo "chrome: display ${DISPLAY} never came up" >&2
    exit 1
fi

# SCREEN_GEOMETRY looks like 1600x1000x24
resolution="${SCREEN_GEOMETRY%x*}"
width="${resolution%x*}"
height="${resolution#*x}"

exec "${CHROME_BIN}" \
    --remote-debugging-port="${APPLY_CDP_PORT:-9222}" \
    --user-data-dir="${APPLY_CHROME_PROFILE_DIR:-/home/assistant/chrome-profile}" \
    --no-sandbox \
    --disable-dev-shm-usage \
    --disable-gpu \
    --no-first-run \
    --no-default-browser-check \
    --disable-session-crashed-bubble \
    --disable-infobars \
    --hide-crash-restore-bubble \
    --password-store=basic \
    --disable-features=Translate,MediaRouter,AutofillServerCommunication \
    --window-position=0,0 \
    --window-size="${width},${height}" \
    "${APPLY_START_URL:-https://www.google.com}"
