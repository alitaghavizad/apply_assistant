"""Entry point: `python -m apply_assistant` (or `python run.py`)."""

from __future__ import annotations

import sys

from .config import load_settings


def main() -> int:
    settings = load_settings()

    if not settings.openai_api_key:
        print(
            "Warning: OPENAI_API_KEY is not set. Copy .env.example to .env and add your key.",
            file=sys.stderr,
        )

    if settings.ui == "web":
        from .web.server import serve

        shown_host = "localhost" if settings.web_host in {"0.0.0.0", "::"} else settings.web_host
        print(f"Apply Assistant is at http://{shown_host}:{settings.web_port}")
        return serve(settings)

    try:
        from .ui.chat_window import ChatWindow
    except ImportError as exc:  # tkinter missing on some Linux distros
        print(
            f"Could not open the desktop window: {exc}\n"
            "Install tkinter (`sudo apt install python3-tk`), or run the web UI with "
            "APPLY_UI=web.",
            file=sys.stderr,
        )
        return 1

    ChatWindow(settings).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
