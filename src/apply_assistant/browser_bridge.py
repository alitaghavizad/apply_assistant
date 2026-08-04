"""Talking to the user's Chrome.

Two supported routes, chosen with `APPLY_BROWSER_MODE`:

* **cdp** (default) — Chrome is started with `--remote-debugging-port`, and the
  Playwright MCP server attaches over the DevTools Protocol. Because Chrome only
  opens that port for the instance that owns its profile directory, the launcher
  uses a dedicated profile under `data/chrome-profile`. Log in to the job boards
  once in that window and it behaves like your normal browser from then on.
* **extension** — the Playwright MCP Chrome extension bridges to your everyday
  Chrome with nothing to restart. Install "Playwright MCP" in Chrome first.
"""

from __future__ import annotations

import json
import socket
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

from .config import Settings


@dataclass(frozen=True)
class TabInfo:
    title: str
    url: str

    def __str__(self) -> str:
        return f"{self.title or '(untitled)'} — {self.url}"


# A corporate HTTP proxy in the environment must not swallow loopback requests,
# so build an opener with proxies explicitly disabled.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _http_json(url: str, timeout: float) -> object | None:
    try:
        with _OPENER.open(url, timeout=timeout) as response:  # noqa: S310 (loopback only)
            return json.loads(response.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, urllib.error.HTTPError, OSError, json.JSONDecodeError,
            TimeoutError):
        return None


def is_cdp_available(settings: Settings, timeout: float = 1.0) -> bool:
    """True when something is answering the DevTools protocol on the CDP port."""
    return _http_json(f"{settings.cdp_endpoint}/json/version", timeout) is not None


def port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.4)
        return sock.connect_ex((host, port)) == 0


def list_tabs(settings: Settings) -> list[TabInfo]:
    """Page-type targets currently open in the attached Chrome."""
    payload = _http_json(f"{settings.cdp_endpoint}/json/list", 2.0)
    if not isinstance(payload, list):
        return []
    return [
        TabInfo(title=str(item.get("title", "")), url=str(item.get("url", "")))
        for item in payload
        if isinstance(item, dict) and item.get("type") == "page"
    ]


def launch_chrome(settings: Settings, start_url: str = "https://www.google.com") -> str:
    """Start a debuggable Chrome and wait for the port. Returns a status message."""
    if settings.browser_mode == "extension":
        return (
            "APPLY_BROWSER_MODE is 'extension', so there is nothing to launch — the assistant "
            "attaches to the Chrome you already have open through the Playwright MCP extension. "
            "If the browser tools are not responding, open the extension in Chrome and make sure "
            "it is connected to this app."
        )

    if is_cdp_available(settings):
        return f"Chrome is already reachable on {settings.cdp_endpoint}."

    if settings.in_container:
        return (
            "Chrome inside the container is managed by supervisor and should already be "
            "running. If the browser panel is blank, check `docker compose logs` for the "
            "`chrome` program, or restart with `docker compose restart`."
        )

    if not settings.chrome_path:
        return (
            "Could not find chrome.exe. Set APPLY_CHROME_PATH in your .env to the full path "
            "of Chrome, then try again."
        )

    if port_in_use(settings.cdp_port):
        return (
            f"Port {settings.cdp_port} is busy but is not speaking the DevTools protocol. "
            "Something else is using it — change APPLY_CDP_PORT in your .env."
        )

    profile_dir = settings.chrome_profile_dir
    profile_dir.mkdir(parents=True, exist_ok=True)

    command = [
        settings.chrome_path,
        f"--remote-debugging-port={settings.cdp_port}",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--restore-last-session",
        start_url,
    ]

    try:
        creationflags = getattr(subprocess, "DETACHED_PROCESS", 0)
        subprocess.Popen(  # noqa: S603 - fixed executable, no shell
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
    except OSError as exc:
        return f"Failed to launch Chrome: {exc}"

    deadline = time.time() + 20
    while time.time() < deadline:
        if is_cdp_available(settings, timeout=0.6):
            return (
                f"Chrome is connected on {settings.cdp_endpoint}.\n"
                f"It uses a dedicated profile at {profile_dir} — sign in to the job site there "
                "once and the assistant will see everything you open in that window."
            )
        time.sleep(0.5)

    return (
        "Chrome was launched but the debugging port never opened. This usually means another "
        "Chrome instance already owns that profile. Close all Chrome windows and try again."
    )


def status_line(settings: Settings) -> str:
    """Short, human-readable connection status for the UI."""
    if settings.browser_mode == "extension":
        return "Chrome: extension bridge"
    if is_cdp_available(settings):
        tabs = list_tabs(settings)
        return f"Chrome: connected ({len(tabs)} tab{'s' if len(tabs) != 1 else ''})"
    return "Chrome: not connected"


def describe_profile_hint(settings: Settings) -> str:
    if settings.browser_mode == "extension":
        return (
            "Apply Assistant is bridged to your everyday Chrome through the Playwright MCP "
            "extension, so it reads whichever tab that extension is sharing.\n\n"
            "There is no separate profile and no debugging port in this mode. If the assistant "
            "cannot see your page, open the Playwright MCP extension in Chrome and connect it "
            "to the tab you want it to read."
        )

    return (
        "Apply Assistant reads the tab that is open in the Chrome window it is attached to.\n\n"
        f"Profile: {settings.chrome_profile_dir}\n"
        f"CDP endpoint: {settings.cdp_endpoint}\n\n"
        "Chrome only exposes the debugging port for the instance that owns its profile "
        "directory, which is why a dedicated profile is used. Sign in to LinkedIn / Workday / "
        "the company's portal in that window once; the session persists."
    )


def playwright_mcp_command(settings: Settings) -> tuple[str, list[str]] | None:
    """The npx command line for the Playwright MCP server, or None if unusable."""
    package = settings.playwright_mcp_package

    if settings.browser_mode == "extension":
        return "npx", ["-y", package, "--extension", "--browser", "chrome"]

    if not is_cdp_available(settings):
        return None

    return "npx", [
        "-y",
        package,
        "--cdp-endpoint",
        settings.cdp_endpoint,
        "--caps",
        "vision",
        "--output-dir",
        str(settings.data_dir / "browser-output"),
        "--timeout-action",
        "10000",
    ]


def resolve_npx() -> str:
    """npx is a .cmd shim on Windows; resolve it so subprocess can spawn it."""
    import shutil

    return shutil.which("npx") or shutil.which("npx.cmd") or "npx"


def npx_available() -> bool:
    import shutil

    return bool(shutil.which("npx") or shutil.which("npx.cmd"))
