"""Runtime configuration for Apply Assistant.

Everything the app needs to know about *where things live* and *how to reach
Chrome* is resolved here, once, at startup.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

# src/apply_assistant/config.py -> src/apply_assistant -> src -> <project root>
PROJECT_ROOT = Path(__file__).resolve().parents[2]

_CHROME_CANDIDATES = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/usr/bin/google-chrome",
)


def _find_chrome() -> str | None:
    for candidate in _CHROME_CANDIDATES:
        if candidate and Path(candidate).exists():
            return candidate
    return shutil.which("chrome") or shutil.which("google-chrome")


def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    """Resolved, absolute paths and connection details."""

    project_root: Path
    cv_dir: Path
    data_dir: Path
    output_dir: Path
    mcp_dir: Path

    openai_api_key: str | None
    model: str | None

    browser_mode: str  # "cdp" | "extension"
    cdp_port: int
    chrome_path: str | None
    chrome_profile_dir: Path
    playwright_mcp_package: str

    ui: str  # "web" | "desktop"
    web_host: str
    web_port: int
    novnc_port: int  # 0 disables the embedded browser panel
    in_container: bool

    disable_tracing: bool

    @property
    def cdp_endpoint(self) -> str:
        # Must be "localhost", not "127.0.0.1": current Chrome builds reject a
        # DevTools request whose Host header is a bare IP address (HTTP 404).
        return f"http://localhost:{self.cdp_port}"

    @property
    def cv_cache_file(self) -> Path:
        return self.data_dir / "cv.json"

    @property
    def cv_text_file(self) -> Path:
        """Plain-text copy of the CV, also read by the documents MCP server."""
        return self.data_dir / "cv.md"

    @property
    def session_db(self) -> Path:
        return self.data_dir / "chat_history.db"

    @property
    def documents_server_script(self) -> Path:
        return self.mcp_dir / "documents_server.py"

    def ensure_dirs(self) -> None:
        for path in (self.cv_dir, self.data_dir, self.output_dir):
            path.mkdir(parents=True, exist_ok=True)


def in_container() -> bool:
    """True when running inside Docker (the image sets APPLY_IN_CONTAINER)."""
    if _env_flag("APPLY_IN_CONTAINER", False):
        return True
    return Path("/.dockerenv").exists()


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "").strip() or default)
    except ValueError:
        return default


def load_settings() -> Settings:
    load_dotenv(PROJECT_ROOT / ".env")

    profile_override = os.getenv("APPLY_CHROME_PROFILE_DIR", "").strip()
    chrome_override = os.getenv("APPLY_CHROME_PATH", "").strip()
    model = os.getenv("APPLY_MODEL", "").strip() or None

    browser_mode = os.getenv("APPLY_BROWSER_MODE", "cdp").strip().lower()
    if browser_mode not in {"cdp", "extension"}:
        browser_mode = "cdp"

    cdp_port = _env_int("APPLY_CDP_PORT", 9222)
    containerized = in_container()

    # In a container there is no desktop, so the web UI is the only option.
    ui = os.getenv("APPLY_UI", "").strip().lower()
    if ui not in {"web", "desktop"}:
        ui = "web" if containerized else "desktop"

    settings = Settings(
        project_root=PROJECT_ROOT,
        cv_dir=PROJECT_ROOT / "cv",
        data_dir=PROJECT_ROOT / "data",
        output_dir=PROJECT_ROOT / "output",
        mcp_dir=PROJECT_ROOT / "mcp_servers",
        openai_api_key=os.getenv("OPENAI_API_KEY", "").strip() or None,
        model=model,
        browser_mode=browser_mode,
        cdp_port=cdp_port,
        chrome_path=chrome_override or _find_chrome(),
        chrome_profile_dir=(
            Path(profile_override) if profile_override else PROJECT_ROOT / "data" / "chrome-profile"
        ),
        playwright_mcp_package=(
            os.getenv("APPLY_PLAYWRIGHT_MCP_PACKAGE", "").strip() or "@playwright/mcp@latest"
        ),
        ui=ui,
        web_host=os.getenv("APPLY_WEB_HOST", "").strip() or "0.0.0.0",
        # Deliberately uncommon ports — 8080/6080 collide with all sorts of things.
        web_port=_env_int("APPLY_WEB_PORT", 8099),
        novnc_port=_env_int("APPLY_NOVNC_PORT", 6099 if containerized else 0),
        in_container=containerized,
        disable_tracing=_env_flag("APPLY_DISABLE_TRACING", False),
    )
    settings.ensure_dirs()
    return settings
