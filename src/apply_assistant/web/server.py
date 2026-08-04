"""FastAPI front end for Apply Assistant.

Same agent, same runtime — the only difference from the desktop build is that the
chat window is a web page. The server owns the transcript so that a page refresh
(or a second tab) shows exactly what everyone else sees.

Protocol, server -> client:
    {"t": "snapshot", "blocks": [...], "state": {...}}   on connect
    {"t": "block",  "block": {"id", "kind", "text"}}     a new transcript block
    {"t": "append", "id": n, "text": "..."}              streamed tokens
    {"t": "state",  "state": {...}}                      status bar / buttons

client -> server:
    {"t": "message", "text": "...", "mode": "answers"}
    {"t": "kickoff", "mode": "documents"}
    {"t": "mode", "mode": "answers"}
    {"t": "cancel"} | {"t": "new_chat"} | {"t": "reload_cv"} | {"t": "connect_chrome"}
    {"t": "page_writes", "value": true}
"""

from __future__ import annotations

import asyncio
import contextlib
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .. import prompts
from ..config import Settings
from ..cv_store import SUPPORTED_SUFFIXES
from ..session_runtime import AssistantRuntime, Event

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_BLOCKS = 400
MAX_UPLOAD_BYTES = 20 * 1024 * 1024


class Transcript:
    """Server-side model of the chat, so reconnecting clients stay in sync."""

    def __init__(self) -> None:
        self.blocks: list[dict[str, Any]] = []
        self._next_id = 1
        self._open_assistant: dict[str, Any] | None = None

    def add(self, kind: str, text: str) -> dict[str, Any]:
        block = {"id": self._next_id, "kind": kind, "text": text}
        self._next_id += 1
        self.blocks.append(block)
        del self.blocks[:-MAX_BLOCKS]
        if kind != "assistant":
            self._open_assistant = None
        return block

    def open_assistant(self) -> dict[str, Any] | None:
        """Start an assistant block; returns it if it is new, else None."""
        if self._open_assistant is not None:
            return None
        self._open_assistant = self.add("assistant", "")
        return self._open_assistant

    def append_delta(self, text: str) -> int | None:
        if self._open_assistant is None:
            return None
        self._open_assistant["text"] += text
        return int(self._open_assistant["id"])

    def close_assistant(self) -> None:
        if self._open_assistant is not None and not self._open_assistant["text"].strip():
            # Nothing streamed into it — drop the empty bubble.
            self.blocks = [b for b in self.blocks if b is not self._open_assistant]
        self._open_assistant = None

    def clear(self) -> None:
        self.blocks.clear()
        self._open_assistant = None


class Bridge:
    """Marshals runtime events (agent thread) onto the web loop and out to clients."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.runtime = AssistantRuntime(settings, self._sink)
        self.transcript = Transcript()
        self.clients: set[WebSocket] = set()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.mode = prompts.MODE_ANSWERS
        self.page_writes = False
        self.ready = False
        self.state: dict[str, Any] = {
            "busy": False,
            "ready": False,
            "cv_name": None,
            "browser_connected": False,
            "browser_status": "starting...",
            "model": settings.model or "SDK default",
            "tool_count": 0,
        }

    # -- runtime thread -------------------------------------------------- #

    def _sink(self, event: Event) -> None:
        loop = self.loop
        if loop is None or loop.is_closed():
            return
        loop.call_soon_threadsafe(self._dispatch, event)

    # -- web loop -------------------------------------------------------- #

    def _dispatch(self, event: Event) -> None:
        kind = event.kind

        if kind == "delta":
            new_block = self.transcript.open_assistant()
            if new_block is not None:
                self._broadcast({"t": "block", "block": dict(new_block)})
            block_id = self.transcript.append_delta(event.text)
            if block_id is not None:
                self._broadcast({"t": "append", "id": block_id, "text": event.text})
            return

        if kind == "assistant_start":
            self.transcript.close_assistant()
            return

        if kind == "assistant_done":
            had_stream = self.transcript._open_assistant is not None
            self.transcript.close_assistant()
            if not had_stream and event.text.strip():
                self._broadcast(
                    {"t": "block", "block": self.transcript.add("assistant", event.text)}
                )
            return

        if kind in {"status", "error", "tool"}:
            self._broadcast({"t": "block", "block": self.transcript.add(kind, event.text)})
            return

        if kind == "ready":
            self.ready = True
            self.state.update(
                {
                    "ready": True,
                    "cv_name": event.data.get("cv_name"),
                    "browser_connected": bool(event.data.get("browser_connected")),
                    "browser_status": event.data.get("browser_status", ""),
                    "tool_count": event.data.get("tool_count", 0),
                    "model": event.data.get("model", self.state["model"]),
                }
            )
            self._push_state()
            return

        if kind == "state":
            self.state.update(
                {
                    "busy": bool(event.data.get("busy")),
                    "cv_name": event.data.get("cv_name"),
                    "browser_connected": bool(event.data.get("browser_connected")),
                    "browser_status": event.data.get("browser_status", ""),
                }
            )
            self._push_state()
            return

    def _push_state(self) -> None:
        self._broadcast({"t": "state", "state": self.snapshot_state()})

    def snapshot_state(self) -> dict[str, Any]:
        return {**self.state, "mode": self.mode, "page_writes": self.page_writes}

    def _broadcast(self, payload: dict[str, Any]) -> None:
        # The send is scheduled, not immediate, so hand over a snapshot: an open
        # assistant block keeps growing as deltas arrive and would otherwise be
        # serialised with text that the client is about to receive again.
        if "block" in payload:
            payload = {**payload, "block": dict(payload["block"])}
        for client in list(self.clients):
            asyncio.create_task(self._send(client, payload))

    async def _send(self, client: WebSocket, payload: dict[str, Any]) -> None:
        try:
            await client.send_json(payload)
        except (WebSocketDisconnect, RuntimeError, ConnectionError):
            self.clients.discard(client)

    # -- actions --------------------------------------------------------- #

    def submit(self, text: str, mode: str) -> None:
        if mode in prompts.MODE_LABELS:
            self.mode = mode
        self._broadcast({"t": "block", "block": self.transcript.add("user", text)})
        self.runtime.send_message(text, self.mode)

    def note(self, text: str) -> None:
        self._broadcast({"t": "block", "block": self.transcript.add("status", text)})


def create_app(settings: Settings) -> FastAPI:
    bridge = Bridge(settings)

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        bridge.loop = asyncio.get_running_loop()
        bridge.runtime.start()
        try:
            yield
        finally:
            await asyncio.get_running_loop().run_in_executor(None, bridge.runtime.stop)

    app = FastAPI(title="Apply Assistant", lifespan=lifespan)

    @app.get("/api/config")
    async def api_config() -> JSONResponse:
        return JSONResponse(
            {
                "novnc_port": settings.novnc_port,
                "in_container": settings.in_container,
                "modes": [
                    {"id": mode, "label": label} for mode, label in prompts.MODE_LABELS.items()
                ],
                "accept": list(SUPPORTED_SUFFIXES),
                "state": bridge.snapshot_state(),
            }
        )

    @app.post("/api/cv")
    async def upload_cv(file: UploadFile = File(...)) -> JSONResponse:
        name = Path(file.filename or "").name
        if not name:
            return JSONResponse({"error": "No filename."}, status_code=400)
        if Path(name).suffix.lower() not in SUPPORTED_SUFFIXES:
            return JSONResponse(
                {"error": f"Unsupported type. Use one of: {', '.join(SUPPORTED_SUFFIXES)}"},
                status_code=400,
            )

        destination = settings.cv_dir / name
        size = 0
        try:
            with destination.open("wb") as handle:
                while chunk := await file.read(1024 * 256):
                    size += len(chunk)
                    if size > MAX_UPLOAD_BYTES:
                        handle.close()
                        destination.unlink(missing_ok=True)
                        return JSONResponse({"error": "File is larger than 20 MB."}, 413)
                    handle.write(chunk)
        except OSError as exc:
            return JSONResponse({"error": f"Could not save the file: {exc}"}, status_code=500)

        bridge.note(f"Received {name} ({size:,} bytes). Extracting...")
        bridge.runtime.reload_cv(destination)
        return JSONResponse({"ok": True, "name": name, "size": size})

    @app.get("/api/documents")
    async def documents() -> JSONResponse:
        items = sorted(
            (item for item in settings.output_dir.iterdir() if item.is_file()),
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )[:50]
        return JSONResponse(
            [
                {"name": item.name, "size": item.stat().st_size, "mtime": item.stat().st_mtime}
                for item in items
            ]
        )

    @app.get("/api/documents/{name}")
    async def document(name: str):
        from fastapi.responses import FileResponse

        path = (settings.output_dir / Path(name).name).resolve()
        if settings.output_dir.resolve() not in path.parents or not path.is_file():
            return JSONResponse({"error": "Not found."}, status_code=404)
        return FileResponse(path, filename=path.name)

    @app.websocket("/ws")
    async def websocket(socket: WebSocket) -> None:
        await socket.accept()
        bridge.clients.add(socket)
        await socket.send_json(
            {
                "t": "snapshot",
                "blocks": bridge.transcript.blocks,
                "state": bridge.snapshot_state(),
            }
        )
        try:
            while True:
                message = await socket.receive_json()
                await _handle_client_message(bridge, message)
        except WebSocketDisconnect:
            pass
        except Exception:  # noqa: BLE001 - one bad client must not kill the server
            pass
        finally:
            bridge.clients.discard(socket)

    if STATIC_DIR.is_dir():
        app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")

    return app


async def _handle_client_message(bridge: Bridge, message: dict[str, Any]) -> None:
    kind = message.get("t")

    if kind == "message":
        text = str(message.get("text", "")).strip()
        if text:
            bridge.submit(text, str(message.get("mode", bridge.mode)))

    elif kind == "kickoff":
        mode = str(message.get("mode", bridge.mode))
        if mode in prompts.KICKOFF_PROMPTS:
            bridge.submit(prompts.KICKOFF_PROMPTS[mode], mode)

    elif kind == "mode":
        mode = str(message.get("mode", ""))
        if mode in prompts.MODE_LABELS:
            bridge.mode = mode
            bridge._push_state()

    elif kind == "page_writes":
        bridge.page_writes = bool(message.get("value"))
        bridge.runtime.set_page_writes(bridge.page_writes)
        bridge._push_state()

    elif kind == "cancel":
        bridge.runtime.cancel()

    elif kind == "new_chat":
        bridge.transcript.clear()
        bridge.runtime.new_chat()
        bridge._broadcast({"t": "snapshot", "blocks": [], "state": bridge.snapshot_state()})

    elif kind == "reload_cv":
        bridge.runtime.reload_cv()

    elif kind == "connect_chrome":
        bridge.runtime.connect_chrome()


def serve(settings: Settings) -> int:
    import uvicorn

    if not STATIC_DIR.is_dir():
        print(f"Static assets are missing at {STATIC_DIR}")
        return 1

    uvicorn.run(
        create_app(settings),
        host=settings.web_host,
        port=settings.web_port,
        log_level="warning",
        ws_ping_interval=20,
        ws_ping_timeout=30,
    )
    return 0
