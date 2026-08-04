#!/usr/bin/env bash
# Container entrypoint: fix up ownership of the bind mounts, then hand over to
# supervisor, which runs the display, the browser, the VNC bridge and the app.
set -euo pipefail

for dir in /app/cv /app/output /app/data "${APPLY_CHROME_PROFILE_DIR:-/home/assistant/chrome-profile}"; do
    mkdir -p "$dir"
    # Bind mounts arrive owned by the host user; ignore failures on read-only or
    # Docker Desktop mounts where this is neither possible nor necessary.
    chown -R assistant:assistant "$dir" 2>/dev/null || true
done

if [ -z "${OPENAI_API_KEY:-}" ]; then
    echo "WARNING: OPENAI_API_KEY is not set — the chat window will open but the" >&2
    echo "         assistant cannot answer. Put it in .env next to compose.yaml." >&2
fi

if [ -z "$(ls -A /app/cv 2>/dev/null | grep -viE '^(readme|\.gitkeep)' || true)" ]; then
    echo "NOTE: no CV in ./cv — you can upload one from the chat window's Load CV button."
fi

echo "----------------------------------------------------------------"
echo " Apply Assistant"
echo "   chat window : http://localhost:${APPLY_WEB_PORT:-8099}"
echo "   browser     : embedded in the page (noVNC on ${APPLY_NOVNC_PORT:-6099})"
echo "----------------------------------------------------------------"

exec supervisord -c /app/docker/supervisord.conf
