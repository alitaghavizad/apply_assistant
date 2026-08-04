"""The async engine behind the chat window.

Tkinter owns the main thread, so the agent runs on its own event loop in a
background thread. The two talk through commands in (thread-safe) and events out
(a callback the UI marshals back onto the Tk thread).

The MCP stdio servers are opened and closed inside a single long-lived task —
anyio's process streams must be entered and exited from the same task, so every
connect/cleanup happens in `_main`.
"""

from __future__ import annotations

import asyncio
import threading
import traceback
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from agents import (
    Agent,
    RunContextWrapper,
    RunResultStreaming,
    Runner,
    SQLiteSession,
    set_tracing_disabled,
)
from agents.mcp import MCPServer

from . import agent_factory, browser_bridge, cv_store, prompts
from .agent_factory import BrowserPolicy
from .config import Settings
from .cv_store import CVError, CVRecord

MAX_TURNS = 40


@dataclass
class Event:
    """Something the UI should show."""

    kind: str  # status | ready | user | delta | tool | tool_done | assistant_done | error | state
    text: str = ""
    data: dict[str, Any] = field(default_factory=dict)


EventSink = Callable[[Event], None]


class AssistantRuntime:
    def __init__(self, settings: Settings, sink: EventSink) -> None:
        self.settings = settings
        self._sink = sink
        self.policy = BrowserPolicy(allow_page_writes=False)

        self.cv: CVRecord | None = None
        self.browser_connected = False
        self.busy = False

        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, name="apply-agent", daemon=True)
        self._commands: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._agent: Agent | None = None
        self._session: SQLiteSession | None = None
        self._browser_server: MCPServer | None = None
        self._stack: AsyncExitStack | None = None
        self._current_run: RunResultStreaming | None = None
        self._started = threading.Event()
        self._last_mode: str | None = None

    # ------------------------------------------------------------------ #
    # Public, called from the Tk thread
    # ------------------------------------------------------------------ #

    def start(self) -> None:
        self._thread.start()

    def stop(self, timeout: float = 8.0) -> None:
        if not self._thread.is_alive():
            return
        self._post({"kind": "stop"})
        self._thread.join(timeout=timeout)

    def send_message(self, text: str, mode: str) -> None:
        self._post({"kind": "user_message", "text": text, "mode": mode})

    def reload_cv(self, path: str | Path | None = None) -> None:
        self._post({"kind": "reload_cv", "path": str(path) if path else None})

    def connect_chrome(self) -> None:
        self._post({"kind": "connect_chrome"})

    def refresh_browser_status(self) -> None:
        self._post({"kind": "refresh_browser"})

    def new_chat(self) -> None:
        self._post({"kind": "new_chat"})

    def set_page_writes(self, allowed: bool) -> None:
        self.policy.allow_page_writes = allowed
        self._emit(
            Event(
                "status",
                "Assistant may type into the page (it still has to ask first)."
                if allowed
                else "Assistant is read-only on web pages.",
            )
        )

    def cancel(self) -> None:
        """Interrupt the run in progress."""

        def _cancel() -> None:
            run = self._current_run
            if run is not None:
                try:
                    run.cancel()
                except Exception:  # noqa: BLE001 - best effort
                    pass

        if self._loop.is_running():
            self._loop.call_soon_threadsafe(_cancel)

    # ------------------------------------------------------------------ #
    # Plumbing
    # ------------------------------------------------------------------ #

    def _post(self, command: dict[str, Any]) -> None:
        self._loop.call_soon_threadsafe(self._commands.put_nowait, command)

    def _emit(self, event: Event) -> None:
        self._sink(event)

    def _emit_state(self) -> None:
        self._emit(
            Event(
                "state",
                data={
                    "busy": self.busy,
                    "browser_connected": self.browser_connected,
                    "cv_name": self.cv.source_name if self.cv else None,
                    "browser_status": browser_bridge.status_line(self.settings),
                },
            )
        )

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._main())
        except Exception:  # noqa: BLE001 - surface anything fatal to the user
            self._emit(Event("error", f"The agent loop crashed:\n{traceback.format_exc()}"))
        finally:
            try:
                self._loop.run_until_complete(self._loop.shutdown_asyncgens())
            finally:
                self._loop.close()

    # ------------------------------------------------------------------ #
    # The one long-lived task
    # ------------------------------------------------------------------ #

    async def _main(self) -> None:
        async with AsyncExitStack() as stack:
            self._stack = stack
            await self._boot(stack)
            self._started.set()

            while True:
                command = await self._commands.get()
                kind = command.get("kind")

                if kind == "stop":
                    break
                try:
                    await self._handle(command)
                except Exception:  # noqa: BLE001 - never kill the loop on one bad turn
                    self._emit(Event("error", traceback.format_exc()))
                    self.busy = False
                    self._emit_state()

        self._stack = None

    async def _boot(self, stack: AsyncExitStack) -> None:
        if self.settings.disable_tracing:
            set_tracing_disabled(True)

        if not self.settings.openai_api_key:
            self._emit(
                Event(
                    "error",
                    "OPENAI_API_KEY is not set. Copy .env.example to .env, add your key, "
                    "and restart.",
                )
            )

        # 1. CV ------------------------------------------------------------
        self._emit(Event("status", "Reading your CV..."))
        await self._load_cv(None)

        # 2. Documents MCP server -----------------------------------------
        self._emit(Event("status", "Starting the documents server..."))
        servers: list[MCPServer] = []
        try:
            documents = agent_factory.build_documents_server(self.settings)
            await stack.enter_async_context(documents)
            servers.append(documents)
        except Exception as exc:  # noqa: BLE001
            self._emit(Event("error", f"Documents MCP server failed to start: {exc}"))

        # 3. Browser MCP server -------------------------------------------
        self._emit(Event("status", "Looking for your Chrome..."))
        browser, problem = agent_factory.build_browser_server(self.settings, self.policy)
        if browser is not None:
            try:
                await stack.enter_async_context(browser)
                servers.append(browser)
                self._browser_server = browser
                self.browser_connected = True
            except Exception as exc:  # noqa: BLE001
                self._emit(Event("error", f"Browser MCP server failed to start: {exc}"))
        elif problem:
            self._emit(Event("status", problem))

        # 4. Agent + session ----------------------------------------------
        self._agent = agent_factory.build_agent(
            self.settings,
            self.cv,
            servers,
            self.policy,
            browser_connected=self.browser_connected,
        )
        self._session = self._new_session()

        # Dynamic tool filters need the run context, so count after the agent exists.
        run_context: RunContextWrapper[Any] = RunContextWrapper(context=None)
        tool_count = len(self._agent.tools)
        for server in servers:
            try:
                tool_count += len(await server.list_tools(run_context, self._agent))
            except Exception:  # noqa: BLE001 - a count is not worth failing over
                pass

        self._emit(
            Event(
                "ready",
                data={
                    "cv_name": self.cv.source_name if self.cv else None,
                    "cv_chars": self.cv.char_count if self.cv else 0,
                    "browser_connected": self.browser_connected,
                    "browser_status": browser_bridge.status_line(self.settings),
                    "tool_count": tool_count,
                    "model": self.settings.model or "SDK default",
                },
            )
        )
        self._emit_state()

    def _new_session(self) -> SQLiteSession:
        return SQLiteSession(
            session_id=f"chat-{datetime.now():%Y%m%d-%H%M%S}",
            db_path=str(self.settings.session_db),
        )

    # ------------------------------------------------------------------ #
    # Commands
    # ------------------------------------------------------------------ #

    async def _handle(self, command: dict[str, Any]) -> None:
        kind = command["kind"]

        if kind == "user_message":
            await self._run_turn(command["text"], command.get("mode", prompts.MODE_ANSWERS))
        elif kind == "reload_cv":
            await self._load_cv(command.get("path"))
            self._sync_instructions()
            self._emit_state()
        elif kind == "connect_chrome":
            await self._connect_chrome()
        elif kind == "refresh_browser":
            self.browser_connected = (
                self._browser_server is not None
                and (
                    self.settings.browser_mode == "extension"
                    or browser_bridge.is_cdp_available(self.settings)
                )
            )
            self._sync_instructions()
            self._emit_state()
        elif kind == "new_chat":
            self._session = self._new_session()
            self._last_mode = None
            self._emit(Event("status", "Started a new conversation. Your CV is still loaded."))

    async def _load_cv(self, path: str | None) -> None:
        loop = asyncio.get_running_loop()
        try:
            if path:
                record = await loop.run_in_executor(
                    None, lambda: cv_store.ingest(self.settings, Path(path))
                )
            else:
                record = await loop.run_in_executor(
                    None, lambda: cv_store.load_or_ingest(self.settings)
                )
        except CVError as exc:
            self._emit(Event("error", f"Could not read that CV: {exc}"))
            return
        except Exception:  # noqa: BLE001
            self._emit(Event("error", f"Could not read that CV:\n{traceback.format_exc()}"))
            return

        self.cv = record
        if record is None:
            self._emit(
                Event(
                    "status",
                    "No CV found. Click 'Load CV' in the toolbar, or drop a PDF/DOCX/TXT into "
                    f"{self.settings.cv_dir} and click Reload.",
                )
            )
        else:
            self._emit(
                Event(
                    "status",
                    f"CV loaded: {record.source_name} ({record.char_count:,} characters). "
                    "It stays in my context for the whole session.",
                )
            )

    def _sync_instructions(self) -> None:
        if self._agent is not None:
            agent_factory.refresh_instructions(
                self._agent, self.cv, browser_connected=self.browser_connected
            )

    async def _connect_chrome(self) -> None:
        if self._stack is None or self._agent is None:
            return

        loop = asyncio.get_running_loop()
        self._emit(Event("status", "Starting a debuggable Chrome..."))
        message = await loop.run_in_executor(
            None, lambda: browser_bridge.launch_chrome(self.settings)
        )
        self._emit(Event("status", message))

        if self._browser_server is not None:
            self.browser_connected = True
            self._emit_state()
            return

        browser, problem = agent_factory.build_browser_server(self.settings, self.policy)
        if browser is None:
            self._emit(Event("status", problem or "Chrome is still not reachable."))
            self._emit_state()
            return

        try:
            await self._stack.enter_async_context(browser)
        except Exception as exc:  # noqa: BLE001
            self._emit(Event("error", f"Could not attach the browser tools: {exc}"))
            self._emit_state()
            return

        self._browser_server = browser
        self.browser_connected = True
        self._agent.mcp_servers = [*self._agent.mcp_servers, browser]
        self._sync_instructions()
        self._emit(Event("status", "Browser tools are live — I can read your open tab now."))
        self._emit_state()

    # ------------------------------------------------------------------ #
    # Running a turn
    # ------------------------------------------------------------------ #

    async def _run_turn(self, text: str, mode: str) -> None:
        if self._agent is None:
            self._emit(Event("error", "The agent is not ready yet."))
            return

        self.busy = True
        self._emit_state()
        self._emit(Event("assistant_start"))

        wrapped = prompts.wrap_user_message(text, mode, full_guidance=mode != self._last_mode)
        self._last_mode = mode
        streamed: RunResultStreaming | None = None
        try:
            streamed = Runner.run_streamed(
                self._agent,
                wrapped,
                session=self._session,
                max_turns=MAX_TURNS,
            )
            self._current_run = streamed

            async for event in streamed.stream_events():
                self._forward(event)

            final = streamed.final_output
            self._emit(Event("assistant_done", str(final) if final is not None else ""))

        except asyncio.CancelledError:
            self._emit(Event("status", "Stopped."))
            self._emit(Event("assistant_done", ""))
        except Exception as exc:  # noqa: BLE001
            self._emit(Event("error", self._explain(exc)))
            self._emit(Event("assistant_done", ""))
        finally:
            self._current_run = None
            self.busy = False
            self._emit_state()

    def _forward(self, event: Any) -> None:
        kind = getattr(event, "type", "")

        if kind == "raw_response_event":
            data = getattr(event, "data", None)
            if getattr(data, "type", "") == "response.output_text.delta":
                delta = getattr(data, "delta", "")
                if delta:
                    self._emit(Event("delta", delta))
            return

        if kind == "run_item_stream_event":
            name = getattr(event, "name", "")
            item = getattr(event, "item", None)
            if name == "tool_called":
                self._emit(Event("tool", self._tool_label(item)))
            elif name == "tool_output":
                self._emit(Event("tool_done", ""))
            return

        if kind == "agent_updated_stream_event":
            return

    @staticmethod
    def _tool_label(item: Any) -> str:
        raw = getattr(item, "raw_item", None)
        name = getattr(raw, "name", None)
        if name is None and isinstance(raw, dict):
            name = raw.get("name")
        pretty = str(name or "tool").replace("_", " ")
        return pretty[:80]

    def _explain(self, exc: Exception) -> str:
        text = f"{type(exc).__name__}: {exc}"
        lowered = text.lower()
        if "api key" in lowered or "401" in lowered:
            return f"{text}\n\nCheck OPENAI_API_KEY in your .env file."
        if "max turns" in lowered:
            return (
                f"{text}\n\nThe task needed more steps than allowed. Try breaking it into "
                "smaller requests."
            )
        if "closedresourceerror" in lowered or "broken" in lowered:
            return (
                f"{text}\n\nAn MCP server dropped out. Restart the app to bring the tools back."
            )
        return f"{text}\n\n{traceback.format_exc(limit=3)}"
