# syntax=docker/dockerfile:1
#
# Apply Assistant — everything in one image: the agent, both MCP servers, a real
# browser on a virtual display, and a web chat UI. The only host requirement is
# Docker.
#
#   docker compose up --build     ->  http://localhost:8099
#
FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DEBIAN_FRONTEND=noninteractive \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    DISPLAY=:99 \
    SCREEN_GEOMETRY=1600x1000x24 \
    APPLY_IN_CONTAINER=1 \
    APPLY_UI=web \
    APPLY_WEB_PORT=8099 \
    APPLY_NOVNC_PORT=6099 \
    APPLY_CDP_PORT=9222 \
    APPLY_CHROME_PROFILE_DIR=/home/assistant/chrome-profile \
    PYTHONPATH=/app/src \
    HOME=/home/assistant

# --------------------------------------------------------------------------- #
# 1. System packages: virtual display, VNC bridge, window manager, supervisor,
#    Node (for the Playwright MCP server), fonts so job pages render properly.
# --------------------------------------------------------------------------- #
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl gnupg tini supervisor procps \
        xvfb x11vnc x11-utils fluxbox novnc websockify \
        fonts-liberation fonts-dejavu-core fonts-noto-core fonts-noto-color-emoji \
    && curl -fsSL https://deb.nodesource.com/setup_22.x -o /tmp/nodesource.sh \
    && bash /tmp/nodesource.sh \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/* /tmp/nodesource.sh

# Distributions disagree on whether noVNC ships vnc.html, vnc_lite.html or both;
# the chat page always asks for vnc.html, so make sure that name resolves.
RUN if [ ! -e /usr/share/novnc/vnc.html ] && [ -e /usr/share/novnc/vnc_lite.html ]; then \
        ln -s vnc_lite.html /usr/share/novnc/vnc.html; \
    fi \
    && [ -e /usr/share/novnc/vnc.html ] \
    && ln -sf vnc.html /usr/share/novnc/index.html

# --------------------------------------------------------------------------- #
# 2. The browser and the Playwright MCP server.
#    Chromium (not Google Chrome) because it is the build Playwright ships for
#    both amd64 and arm64 — Google Chrome has no arm64 Linux build, which would
#    break Apple Silicon.
# --------------------------------------------------------------------------- #
ARG PLAYWRIGHT_MCP_VERSION=latest
RUN npm install -g "@playwright/mcp@${PLAYWRIGHT_MCP_VERSION}" playwright \
    && playwright install --with-deps chromium \
    && found="$(find /ms-playwright -type f -name chrome -path '*chrome-linux*' | head -1)" \
    && if [ -z "$found" ]; then echo "no chromium binary under /ms-playwright" >&2; exit 1; fi \
    && ln -sf "$found" /usr/local/bin/chrome \
    && /usr/local/bin/chrome --version \
    && npm cache clean --force \
    && rm -rf /var/lib/apt/lists/* /root/.npm

ENV CHROME_BIN=/usr/local/bin/chrome \
    APPLY_CHROME_PATH=/usr/local/bin/chrome

# --------------------------------------------------------------------------- #
# 3. Python dependencies (own layer, so app edits do not reinstall them).
# --------------------------------------------------------------------------- #
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

# --------------------------------------------------------------------------- #
# 4. The application.
# --------------------------------------------------------------------------- #
WORKDIR /app
COPY src/ /app/src/
COPY mcp_servers/ /app/mcp_servers/
COPY samples/ /app/samples/
COPY docker/ /app/docker/

# Non-root user for every long-running process. Chrome still needs --no-sandbox
# (its setuid sandbox does not work in an unprivileged container), so the
# container itself is the security boundary — see README.
RUN useradd --create-home --uid 1000 --shell /bin/bash assistant \
    && mkdir -p /app/cv /app/output /app/data /home/assistant/chrome-profile \
    && chmod +x /app/docker/*.sh \
    && chown -R assistant:assistant /app /home/assistant /ms-playwright

EXPOSE 8099 6099

HEALTHCHECK --interval=30s --timeout=5s --start-period=45s --retries=3 \
    CMD python -c "import urllib.request as u, os; \
u.build_opener(u.ProxyHandler({})).open('http://localhost:' + os.environ['APPLY_WEB_PORT'] + '/api/config', timeout=4)" \
    || exit 1

ENTRYPOINT ["/usr/bin/tini", "--", "/app/docker/entrypoint.sh"]
