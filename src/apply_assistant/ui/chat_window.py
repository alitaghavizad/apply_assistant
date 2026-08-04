"""The chat window that opens when the app starts."""

from __future__ import annotations

import queue
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, ttk
from typing import Any

from .. import browser_bridge, prompts
from ..config import Settings
from ..cv_store import SUPPORTED_SUFFIXES
from ..session_runtime import AssistantRuntime, Event

# --------------------------------------------------------------------------- #
# Palette
# --------------------------------------------------------------------------- #

BG = "#12141a"
PANEL = "#1a1d26"
PANEL_ALT = "#222633"
BORDER = "#2c3140"
FG = "#e6e8ef"
MUTED = "#8b93a7"
ACCENT = "#5b8cff"
ACCENT_ALT = "#3ecf8e"
WARN = "#ffb454"
ERROR = "#ff6b6b"

FONT_UI = ("Segoe UI", 10)
FONT_UI_BOLD = ("Segoe UI", 10, "bold")
FONT_TITLE = ("Segoe UI Semibold", 13)
FONT_CHAT = ("Segoe UI", 11)
FONT_MONO = ("Cascadia Mono", 10)


class ChatWindow:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.mode = prompts.MODE_ANSWERS
        self.ready = False
        self.busy = False
        self.cv_loaded = False
        self._streamed_any = False
        self._assistant_open = False
        self._prompted_for_cv = False

        self.events: queue.Queue[Event] = queue.Queue()
        self.runtime = AssistantRuntime(settings, self.events.put)

        self.root = tk.Tk()
        self.root.title("Apply Assistant")
        self.root.geometry("1020x760")
        self.root.minsize(760, 560)
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self._build_styles()
        self._build_header()
        self._build_modes()
        self._build_transcript()
        self._build_composer()
        self._build_statusbar()

        self._greet()
        self.root.after(40, self._pump)
        self.runtime.start()

    # ------------------------------------------------------------------ #
    # Layout
    # ------------------------------------------------------------------ #

    def _build_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TFrame", background=BG)
        style.configure("Panel.TFrame", background=PANEL)
        style.configure("TLabel", background=BG, foreground=FG, font=FONT_UI)
        style.configure("Muted.TLabel", background=BG, foreground=MUTED, font=FONT_UI)
        style.configure("Title.TLabel", background=BG, foreground=FG, font=FONT_TITLE)
        style.configure("Status.TLabel", background=PANEL, foreground=MUTED, font=("Segoe UI", 9))
        style.configure(
            "Tool.TButton",
            background=PANEL_ALT,
            foreground=FG,
            font=FONT_UI,
            borderwidth=0,
            padding=(10, 6),
        )
        style.map(
            "Tool.TButton",
            background=[("active", BORDER), ("disabled", PANEL)],
            foreground=[("disabled", MUTED)],
        )
        style.configure(
            "Accent.TButton",
            background=ACCENT,
            foreground="#ffffff",
            font=FONT_UI_BOLD,
            borderwidth=0,
            padding=(16, 9),
        )
        style.map("Accent.TButton", background=[("active", "#4a79e6"), ("disabled", "#38415c")])
        style.configure(
            "Switch.TCheckbutton",
            background=BG,
            foreground=MUTED,
            font=("Segoe UI", 9),
            focuscolor=BG,
        )
        style.map("Switch.TCheckbutton", background=[("active", BG)], foreground=[("active", FG)])

    def _build_header(self) -> None:
        header = ttk.Frame(self.root, style="TFrame", padding=(16, 12, 16, 6))
        header.pack(fill="x")

        left = ttk.Frame(header, style="TFrame")
        left.pack(side="left", fill="x", expand=True)
        ttk.Label(left, text="Apply Assistant", style="Title.TLabel").pack(anchor="w")
        self.subtitle = ttk.Label(
            left, text="Starting up...", style="Muted.TLabel"
        )
        self.subtitle.pack(anchor="w", pady=(2, 0))

        right = ttk.Frame(header, style="TFrame")
        right.pack(side="right")
        self.btn_load_cv = ttk.Button(
            right, text="Load CV", style="Tool.TButton", command=self._choose_cv
        )
        self.btn_load_cv.pack(side="left", padx=3)
        ttk.Button(
            right, text="Reload CV", style="Tool.TButton", command=self.runtime.reload_cv
        ).pack(side="left", padx=3)
        self.btn_chrome = ttk.Button(
            right, text="Connect Chrome", style="Tool.TButton", command=self._connect_chrome
        )
        self.btn_chrome.pack(side="left", padx=3)
        ttk.Button(
            right, text="Output", style="Tool.TButton", command=self._open_output
        ).pack(side="left", padx=3)
        ttk.Button(
            right, text="New chat", style="Tool.TButton", command=self._new_chat
        ).pack(side="left", padx=3)

    def _build_modes(self) -> None:
        bar = ttk.Frame(self.root, style="TFrame", padding=(16, 6, 16, 6))
        bar.pack(fill="x")

        self.mode_buttons: dict[str, tk.Button] = {}
        for mode in (prompts.MODE_ANSWERS, prompts.MODE_DOCUMENTS):
            icon = "①" if mode == prompts.MODE_ANSWERS else "②"
            button = tk.Button(
                bar,
                text=f"  {icon}  {prompts.MODE_LABELS[mode]}  ",
                font=FONT_UI_BOLD,
                bg=PANEL_ALT,
                fg=FG,
                activebackground=BORDER,
                activeforeground=FG,
                relief="flat",
                bd=0,
                cursor="hand2",
                pady=12,
                command=lambda m=mode: self._activate_mode(m),
            )
            button.pack(side="left", expand=True, fill="x", padx=(0, 8))
            self.mode_buttons[mode] = button

        self.writes_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            bar,
            text="Let assistant type into the page",
            variable=self.writes_var,
            style="Switch.TCheckbutton",
            command=lambda: self.runtime.set_page_writes(self.writes_var.get()),
        ).pack(side="left", padx=(8, 0))

        self._paint_modes()

    def _build_transcript(self) -> None:
        wrapper = tk.Frame(self.root, bg=BORDER, padx=1, pady=1)
        wrapper.pack(fill="both", expand=True, padx=16, pady=(6, 6))

        self.transcript = tk.Text(
            wrapper,
            wrap="word",
            bg=PANEL,
            fg=FG,
            insertbackground=FG,
            font=FONT_CHAT,
            relief="flat",
            padx=18,
            pady=16,
            spacing1=2,
            spacing3=6,
            state="disabled",
            cursor="arrow",
        )
        scrollbar = ttk.Scrollbar(wrapper, command=self.transcript.yview)
        self.transcript.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.transcript.pack(side="left", fill="both", expand=True)

        text = self.transcript
        text.tag_configure("speaker_user", foreground=ACCENT, font=("Segoe UI", 10, "bold"),
                           spacing1=10)
        text.tag_configure("speaker_bot", foreground=ACCENT_ALT, font=("Segoe UI", 10, "bold"),
                           spacing1=10)
        text.tag_configure("user", foreground=FG, lmargin1=14, lmargin2=14)
        text.tag_configure("assistant", foreground=FG, lmargin1=14, lmargin2=14)
        text.tag_configure("system", foreground=MUTED, font=("Segoe UI", 9, "italic"),
                           lmargin1=14, lmargin2=14, spacing1=4)
        text.tag_configure("tool", foreground=WARN, font=FONT_MONO, lmargin1=14, lmargin2=14)
        text.tag_configure("error", foreground=ERROR, font=FONT_MONO, lmargin1=14, lmargin2=14,
                           spacing1=6)
        text.tag_configure("hint", foreground=MUTED, lmargin1=14, lmargin2=14)

    def _build_composer(self) -> None:
        composer = ttk.Frame(self.root, style="TFrame", padding=(16, 0, 16, 8))
        composer.pack(fill="x")

        box = tk.Frame(composer, bg=BORDER, padx=1, pady=1)
        box.pack(side="left", fill="both", expand=True)

        self.entry = tk.Text(
            box,
            height=3,
            wrap="word",
            bg=PANEL,
            fg=FG,
            insertbackground=ACCENT,
            font=FONT_CHAT,
            relief="flat",
            padx=12,
            pady=10,
        )
        self.entry.pack(fill="both", expand=True)
        self.entry.bind("<Return>", self._on_return)
        self.entry.bind("<Shift-Return>", lambda _event: None)

        side = ttk.Frame(composer, style="TFrame")
        side.pack(side="left", padx=(10, 0), fill="y")
        self.btn_send = ttk.Button(
            side, text="Send", style="Accent.TButton", command=self._send_from_entry
        )
        self.btn_send.pack(fill="x")
        self.btn_stop = ttk.Button(
            side, text="Stop", style="Tool.TButton", command=self.runtime.cancel, state="disabled"
        )
        self.btn_stop.pack(fill="x", pady=(6, 0))

    def _build_statusbar(self) -> None:
        bar = tk.Frame(self.root, bg=PANEL, height=26)
        bar.pack(fill="x", side="bottom")
        self.status_cv = ttk.Label(bar, text="CV: —", style="Status.TLabel")
        self.status_cv.pack(side="left", padx=(18, 14), pady=4)
        self.status_browser = ttk.Label(bar, text="Chrome: —", style="Status.TLabel")
        self.status_browser.pack(side="left", padx=14)
        self.status_activity = ttk.Label(bar, text="", style="Status.TLabel")
        self.status_activity.pack(side="right", padx=18)

    # ------------------------------------------------------------------ #
    # Transcript helpers
    # ------------------------------------------------------------------ #

    def _append(self, text: str, tag: str) -> None:
        self.transcript.configure(state="normal")
        self.transcript.insert("end", text, tag)
        self.transcript.configure(state="disabled")
        self.transcript.see("end")

    def _speaker(self, label: str, tag: str) -> None:
        self._append(f"\n{label}\n", tag)

    def _greet(self) -> None:
        self._speaker("Apply Assistant", "speaker_bot")
        self._append(
            "I keep your CV in context and help you get through job applications.\n\n",
            "assistant",
        )
        self._append(
            "Pick one of the two buttons above:\n"
            "  ①  Give me the answers — I read the application form open in Chrome, list every "
            "question, and draft answers from your CV.\n"
            "  ②  Generate CV & cover letter — I read the posting and write a tailored CV and "
            "cover letter, saved to the output folder.\n\n"
            "Or just type a question. Everything I write is grounded in your real CV — I will "
            "ask rather than invent.\n",
            "hint",
        )

    # ------------------------------------------------------------------ #
    # Actions
    # ------------------------------------------------------------------ #

    def _paint_modes(self) -> None:
        for mode, button in self.mode_buttons.items():
            active = mode == self.mode
            button.configure(
                bg=ACCENT if active else PANEL_ALT,
                fg="#ffffff" if active else FG,
                activebackground="#4a79e6" if active else BORDER,
            )

    def _activate_mode(self, mode: str) -> None:
        self.mode = mode
        self._paint_modes()
        if not self._guard_ready():
            return
        self._submit(prompts.KICKOFF_PROMPTS[mode])

    def _guard_ready(self) -> bool:
        if not self.ready:
            self._append("\nStill starting up — one moment.\n", "system")
            return False
        if self.busy:
            self._append("\nI'm still working on the previous request.\n", "system")
            return False
        return True

    def _on_return(self, event: tk.Event) -> str | None:
        if event.state & 0x0001:  # Shift held -> newline
            return None
        self._send_from_entry()
        return "break"

    def _send_from_entry(self) -> None:
        text = self.entry.get("1.0", "end").strip()
        if not text:
            return
        if not self._guard_ready():
            return
        self.entry.delete("1.0", "end")
        self._submit(text)

    def _submit(self, text: str) -> None:
        self._speaker("You", "speaker_user")
        self._append(text + "\n", "user")
        self.runtime.send_message(text, self.mode)

    def _choose_cv(self) -> None:
        patterns = " ".join(f"*{suffix}" for suffix in SUPPORTED_SUFFIXES)
        path = filedialog.askopenfilename(
            title="Select your CV",
            filetypes=[("CV files", patterns), ("All files", "*.*")],
        )
        if path:
            self._append(f"\nLoading CV from {path}...\n", "system")
            self.runtime.reload_cv(path)

    def _connect_chrome(self) -> None:
        if self.settings.browser_mode == "extension":
            self._append(
                "\n" + browser_bridge.describe_profile_hint(self.settings) + "\n", "system"
            )
            if self.btn_chrome.cget("text") == "Chrome connected":
                return
            if messagebox.askyesno(
                "Extension mode",
                "APPLY_BROWSER_MODE is set to 'extension' but the browser tools did not "
                "start.\n\nInstall the Playwright MCP extension in Chrome, then restart "
                "this app.\n\nOpen the install page now?",
            ):
                webbrowser.open("https://github.com/microsoft/playwright-mcp#browser-extension")
            return

        self._append("\n" + browser_bridge.describe_profile_hint(self.settings) + "\n", "system")
        self.runtime.connect_chrome()

    def _open_output(self) -> None:
        webbrowser.open(self.settings.output_dir.as_uri())

    def _new_chat(self) -> None:
        self.runtime.new_chat()
        self.transcript.configure(state="normal")
        self.transcript.delete("1.0", "end")
        self.transcript.configure(state="disabled")
        self._greet()

    # ------------------------------------------------------------------ #
    # Event pump (runtime thread -> Tk thread)
    # ------------------------------------------------------------------ #

    def _pump(self) -> None:
        try:
            while True:
                self._handle_event(self.events.get_nowait())
        except queue.Empty:
            pass
        self.root.after(40, self._pump)

    def _handle_event(self, event: Event) -> None:
        kind = event.kind

        if kind == "status":
            self._append(f"\n· {event.text}\n", "system")

        elif kind == "error":
            self._close_assistant_block()
            self._append(f"\n⚠ {event.text}\n", "error")

        elif kind == "ready":
            self._on_ready(event.data)

        elif kind == "state":
            self._on_state(event.data)

        elif kind == "assistant_start":
            self._streamed_any = False
            self._assistant_open = False

        elif kind == "delta":
            if not self._assistant_open:
                self._speaker("Apply Assistant", "speaker_bot")
                self._assistant_open = True
            self._streamed_any = True
            self._append(event.text, "assistant")

        elif kind == "tool":
            self._append(f"\n  ⚙ {event.text}\n", "tool")
            self._assistant_open = False

        elif kind == "assistant_done":
            if not self._streamed_any and event.text.strip():
                self._speaker("Apply Assistant", "speaker_bot")
                self._append(event.text + "\n", "assistant")
            elif self._streamed_any:
                self._append("\n", "assistant")
            self._close_assistant_block()

    def _close_assistant_block(self) -> None:
        self._assistant_open = False
        self._streamed_any = False

    def _on_ready(self, data: dict[str, Any]) -> None:
        self.ready = True
        cv_name = data.get("cv_name")
        self.cv_loaded = bool(cv_name)
        model = data.get("model")
        tools = data.get("tool_count", 0)

        self.subtitle.configure(
            text=f"{model}  ·  {tools} tools  ·  {data.get('browser_status', '')}"
        )
        self._append(
            f"\nReady. {tools} tools connected"
            + (f", CV: {cv_name}" if cv_name else ", no CV loaded")
            + ".\n",
            "system",
        )

        if not data.get("browser_connected"):
            self._append(
                "Chrome is not connected yet, so I cannot read your open tab. "
                "Click 'Connect Chrome' when you want that.\n",
                "hint",
            )
        if not cv_name and not self._prompted_for_cv:
            self._prompted_for_cv = True
            self.root.after(300, self._prompt_for_cv)

    def _prompt_for_cv(self) -> None:
        if messagebox.askyesno(
            "Load your CV",
            "I could not find a CV in the project's cv/ folder.\n\n"
            "Pick your CV now? (PDF, DOCX, TXT or Markdown)",
        ):
            self._choose_cv()

    def _on_state(self, data: dict[str, Any]) -> None:
        self.busy = bool(data.get("busy"))
        cv_name = data.get("cv_name")
        self.cv_loaded = bool(cv_name)

        self.status_cv.configure(text=f"CV: {cv_name}" if cv_name else "CV: not loaded")
        self.status_browser.configure(text=data.get("browser_status", "Chrome: —"))
        self.status_activity.configure(text="Working..." if self.busy else "Idle")
        self.btn_send.configure(state="disabled" if self.busy else "normal")
        self.btn_stop.configure(state="normal" if self.busy else "disabled")
        self.btn_chrome.configure(
            text="Chrome connected" if data.get("browser_connected") else "Connect Chrome"
        )

    # ------------------------------------------------------------------ #
    # Lifecycle
    # ------------------------------------------------------------------ #

    def _on_close(self) -> None:
        self.status_activity.configure(text="Shutting down...")
        self.root.update_idletasks()
        self.runtime.stop()
        self.root.destroy()

    def run(self) -> None:
        self.entry.focus_set()
        self.root.mainloop()
