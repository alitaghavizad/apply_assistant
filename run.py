"""Launch Apply Assistant without installing the package.

    python run.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from apply_assistant.__main__ import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
