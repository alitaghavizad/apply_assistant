"""Assembles the MCP servers, the local tools and the agent itself."""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass, field

from agents import Agent, ModelSettings, function_tool
from agents.mcp import MCPServer, MCPServerStdio, ToolFilterContext

from . import browser_bridge, prompts
from .config import Settings
from .cv_store import CVRecord

# Playwright MCP tools that change the page rather than just read it. They are
# hidden from the model entirely while the "let the assistant type" switch is off,
# which is a harder guarantee than asking it nicely in the prompt.
PAGE_WRITE_TOOLS = frozenset(
    {
        "browser_click",
        "browser_type",
        "browser_fill_form",
        "browser_press_key",
        "browser_select_option",
        "browser_drag",
        "browser_file_upload",
        "browser_handle_dialog",
        "browser_evaluate",
    }
)


@dataclass
class BrowserPolicy:
    """Mutable switch the UI flips; read on every tool listing."""

    allow_page_writes: bool = False


@dataclass
class AgentBundle:
    agent: Agent
    servers: list[MCPServer] = field(default_factory=list)
    browser_connected: bool = False
    notes: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# MCP servers
# --------------------------------------------------------------------------- #


def build_documents_server(settings: Settings) -> MCPServerStdio:
    """Our own stdio MCP server: CV access + document generation."""
    env = os.environ.copy()
    env.update(
        {
            "APPLY_CV_FILE": str(settings.cv_text_file),
            "APPLY_OUTPUT_DIR": str(settings.output_dir),
            "APPLY_DATA_DIR": str(settings.data_dir),
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUNBUFFERED": "1",
        }
    )
    return MCPServerStdio(
        name="documents",
        params={
            "command": sys.executable,
            "args": [str(settings.documents_server_script)],
            "cwd": str(settings.project_root),
            "env": env,
        },
        cache_tools_list=True,
        client_session_timeout_seconds=30,
    )


def build_browser_server(
    settings: Settings, policy: BrowserPolicy
) -> tuple[MCPServerStdio | None, str | None]:
    """Playwright MCP wired to the user's Chrome. Returns (server, problem)."""
    if not browser_bridge.npx_available():
        return None, (
            "Node.js / npx was not found on PATH, so the browser tools are unavailable. "
            "Install Node 18+ from nodejs.org and restart the app."
        )

    command = browser_bridge.playwright_mcp_command(settings)
    if command is None:
        return None, (
            f"No debuggable Chrome on {settings.cdp_endpoint}. "
            "Use the Connect Chrome button to start one."
        )

    _, args = command

    def tool_filter(context: ToolFilterContext, tool) -> bool:
        name = getattr(tool, "name", "")
        if name in PAGE_WRITE_TOOLS and not policy.allow_page_writes:
            return False
        return True

    server = MCPServerStdio(
        name="browser",
        params={
            "command": browser_bridge.resolve_npx(),
            "args": args,
            "cwd": str(settings.project_root),
            "env": os.environ.copy(),
        },
        # Re-listed each turn so flipping the write switch takes effect immediately.
        cache_tools_list=False,
        client_session_timeout_seconds=120,
        tool_filter=tool_filter,
    )
    return server, None


# --------------------------------------------------------------------------- #
# Local (in-process) tools
# --------------------------------------------------------------------------- #


def build_local_tools(settings: Settings, policy: BrowserPolicy) -> list:
    @function_tool
    def list_open_chrome_tabs() -> str:
        """List the tabs currently open in the user's connected Chrome.

        Cheap way to see what the user is looking at before taking a page snapshot.
        """
        if not browser_bridge.is_cdp_available(settings):
            return (
                "Chrome is not connected. Ask the user to press the Connect Chrome button "
                "in the toolbar."
            )
        tabs = browser_bridge.list_tabs(settings)
        if not tabs:
            return "Chrome is connected but has no open page tabs."
        return "\n".join(f"{index}. {tab}" for index, tab in enumerate(tabs, start=1))

    @function_tool
    def get_page_write_permission() -> str:
        """Check whether the user currently allows typing into the page.

        Call before offering to fill a form, so you do not promise something you cannot do.
        """
        if policy.allow_page_writes:
            return (
                "ALLOWED: you may type into and click on the page — but still show the user "
                "what you will enter and get a yes first, and never press final Submit."
            )
        return (
            "READ_ONLY: page-editing tools are switched off. You can read the page and give the "
            "user text to paste. If they want you to fill the form, tell them to tick "
            "'Let assistant type into the page' in the toolbar."
        )

    @function_tool
    def open_output_folder() -> str:
        """Open the folder containing the generated CVs, cover letters and answer sheets."""
        path = settings.output_dir
        try:
            if sys.platform.startswith("win"):
                os.startfile(str(path))  # noqa: S606 - user's own output folder
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])  # noqa: S603,S607
            else:
                subprocess.Popen(["xdg-open", str(path)])  # noqa: S603,S607
        except OSError as exc:
            return f"Could not open the folder ({exc}). It is at {path}."
        return f"Opened {path}."

    tools = [get_page_write_permission, open_output_folder]
    # Extension mode has no CDP port to query — Playwright's own `browser_tabs`
    # tool is the only way to enumerate tabs there, and offering the CDP lister
    # alongside it makes the agent announce "Chrome is not connected" while the
    # extension bridge is working perfectly well.
    if settings.browser_mode != "extension":
        tools.insert(0, list_open_chrome_tabs)
    return tools


# --------------------------------------------------------------------------- #
# The agent
# --------------------------------------------------------------------------- #


def build_agent(
    settings: Settings,
    cv: CVRecord | None,
    servers: list[MCPServer],
    policy: BrowserPolicy,
    *,
    browser_connected: bool,
) -> Agent:
    model_settings = ModelSettings(parallel_tool_calls=True)

    kwargs: dict = {
        "name": "Apply Assistant",
        "instructions": prompts.build_instructions(cv, browser_connected=browser_connected),
        "tools": build_local_tools(settings, policy),
        "mcp_servers": servers,
        "model_settings": model_settings,
    }
    if settings.model:
        kwargs["model"] = settings.model
    return Agent(**kwargs)


def refresh_instructions(
    agent: Agent, cv: CVRecord | None, *, browser_connected: bool
) -> None:
    """Re-pin the CV / browser status into the system prompt without rebuilding the agent."""
    agent.instructions = prompts.build_instructions(cv, browser_connected=browser_connected)
