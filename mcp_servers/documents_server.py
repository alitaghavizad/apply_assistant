"""Documents MCP server for Apply Assistant.

A stdio MCP server that owns everything on disk: the ingested CV, the generated
CVs / cover letters / answer sheets, and the application log.

The parent app launches it with these environment variables:
    APPLY_CV_FILE      path to the extracted CV text (data/cv.md)
    APPLY_OUTPUT_DIR   where generated documents are written
    APPLY_DATA_DIR     where the application log lives

Run standalone for debugging:
    python mcp_servers/documents_server.py
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #

_ROOT = Path(__file__).resolve().parents[1]
CV_FILE = Path(os.getenv("APPLY_CV_FILE") or _ROOT / "data" / "cv.md")
OUTPUT_DIR = Path(os.getenv("APPLY_OUTPUT_DIR") or _ROOT / "output")
DATA_DIR = Path(os.getenv("APPLY_DATA_DIR") or _ROOT / "data")
APPLICATION_LOG = DATA_DIR / "applications.jsonl"

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
DATA_DIR.mkdir(parents=True, exist_ok=True)

mcp = FastMCP(
    "apply-assistant-documents",
    instructions=(
        "Read the user's CV and write tailored application documents "
        "(CVs, cover letters, answer sheets) to the output folder."
    ),
)

# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

_SLUG_STRIP = re.compile(r"[^a-zA-Z0-9]+")


def _slug(value: str, fallback: str = "untitled") -> str:
    normalized = unicodedata.normalize("NFKD", value or "")
    ascii_only = normalized.encode("ascii", "ignore").decode("ascii")
    slug = _SLUG_STRIP.sub("-", ascii_only).strip("-").lower()
    return (slug or fallback)[:60]


def _safe_output_path(filename: str, default_suffix: str) -> Path:
    """Resolve `filename` inside OUTPUT_DIR, refusing to escape it."""
    name = Path(filename).name  # drop any directory component
    if not name:
        raise ValueError("filename must not be empty")
    if not Path(name).suffix:
        name = f"{name}{default_suffix}"
    path = (OUTPUT_DIR / name).resolve()
    if OUTPUT_DIR.resolve() not in path.parents:
        raise ValueError("filename must stay inside the output folder")
    return path


def _unique(path: Path) -> Path:
    if not path.exists():
        return path
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return path.with_name(f"{path.stem}-{stamp}{path.suffix}")


def _relative(path: Path) -> str:
    try:
        return str(path.relative_to(_ROOT))
    except ValueError:
        return str(path)


# --------------------------------------------------------------------------- #
# CV access
# --------------------------------------------------------------------------- #


@mcp.tool(
    title="Read the user's CV",
    description=(
        "Return the full text of the user's stored CV. The CV is already summarised in your "
        "system context — call this only when you need exact wording, dates or numbers."
    ),
)
def get_cv_text() -> str:
    if not CV_FILE.exists():
        return "NO_CV_STORED: the user has not provided a CV yet. Ask them to load one."
    return CV_FILE.read_text(encoding="utf-8")


@mcp.tool(
    title="Search the CV",
    description=(
        "Case-insensitive search over the stored CV. Returns matching lines with surrounding "
        "context. Use it to check whether the user really has a given skill or employer before "
        "claiming it in an answer."
    ),
)
def search_cv(query: str, context_lines: int = 2) -> str:
    if not CV_FILE.exists():
        return "NO_CV_STORED"
    lines = CV_FILE.read_text(encoding="utf-8").splitlines()
    needle = query.lower().strip()
    if not needle:
        return "Empty query."

    window = max(0, min(int(context_lines), 10))
    hits: list[str] = []
    for index, line in enumerate(lines):
        if needle in line.lower():
            start = max(0, index - window)
            end = min(len(lines), index + window + 1)
            block = "\n".join(lines[start:end]).strip()
            hits.append(f"[line {index + 1}]\n{block}")
        if len(hits) >= 12:
            break

    if not hits:
        return f"NO_MATCH for {query!r} — do not claim this in an answer without asking the user."
    return "\n\n---\n\n".join(hits)


# --------------------------------------------------------------------------- #
# Writing documents
# --------------------------------------------------------------------------- #


@mcp.tool(
    title="Save a markdown document",
    description=(
        "Write a markdown document (tailored CV, cover letter, notes) into the output folder. "
        "Returns the saved path. Always show the user the content in chat as well."
    ),
)
def save_document(filename: str, content: str, overwrite: bool = False) -> str:
    path = _safe_output_path(filename, ".md")
    if not overwrite:
        path = _unique(path)
    path.write_text(content, encoding="utf-8")
    return f"Saved {_relative(path)} ({len(content)} characters)."


@mcp.tool(
    title="Save a Word (.docx) document",
    description=(
        "Convert markdown to a formatted Word document and save it in the output folder. "
        "Supports #/##/### headings, - bullets, 1. numbered lists, **bold**, *italic* and --- rules. "
        "Use this for the final CV and cover letter so the user can submit them directly."
    ),
)
def save_docx(filename: str, markdown: str, overwrite: bool = False) -> str:
    try:
        from docx import Document
        from docx.shared import Pt
    except ImportError:
        return "python-docx is not installed; save as markdown with save_document instead."

    path = _safe_output_path(filename, ".docx")
    if path.suffix.lower() != ".docx":
        path = path.with_suffix(".docx")
    if not overwrite:
        path = _unique(path)

    document = Document()
    style = document.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(11)

    bullet_re = re.compile(r"^\s*[-*+]\s+(.*)$")
    numbered_re = re.compile(r"^\s*\d+[.)]\s+(.*)$")

    for raw_line in markdown.splitlines():
        line = raw_line.rstrip()
        stripped = line.strip()

        if not stripped:
            continue
        if set(stripped) <= {"-", "_", "*"} and len(stripped) >= 3:
            document.add_paragraph()  # horizontal rule -> spacer
            continue

        if stripped.startswith("#"):
            level = len(stripped) - len(stripped.lstrip("#"))
            text = stripped[level:].strip()
            document.add_heading(text, level=min(level, 4))
            continue

        bullet = bullet_re.match(line)
        if bullet:
            _add_rich_text(document.add_paragraph(style="List Bullet"), bullet.group(1))
            continue

        numbered = numbered_re.match(line)
        if numbered:
            _add_rich_text(document.add_paragraph(style="List Number"), numbered.group(1))
            continue

        _add_rich_text(document.add_paragraph(), stripped)

    document.save(str(path))
    return f"Saved {_relative(path)}."


_INLINE_RE = re.compile(r"(\*\*.+?\*\*|__.+?__|\*[^*]+?\*|_[^_]+?_|`[^`]+?`)")


def _add_rich_text(paragraph: Any, text: str) -> None:
    """Add `text` to a python-docx paragraph, honouring simple inline markdown."""
    for token in _INLINE_RE.split(text):
        if not token:
            continue
        if (token.startswith("**") and token.endswith("**")) or (
            token.startswith("__") and token.endswith("__")
        ):
            paragraph.add_run(token[2:-2]).bold = True
        elif (token.startswith("*") and token.endswith("*")) or (
            token.startswith("_") and token.endswith("_")
        ):
            paragraph.add_run(token[1:-1]).italic = True
        elif token.startswith("`") and token.endswith("`"):
            run = paragraph.add_run(token[1:-1])
            run.font.name = "Consolas"
        else:
            paragraph.add_run(token)


@mcp.tool(
    title="Save an application answer sheet",
    description=(
        "Save the questions found on a job application page together with the drafted answers, "
        "as a markdown file the user can copy from. `answers` is a list of "
        "{question, answer, notes?} objects."
    ),
)
def save_answer_sheet(
    company: str,
    role: str,
    answers: list[dict[str, str]],
    job_url: str = "",
) -> str:
    stamp = datetime.now().strftime("%Y-%m-%d")
    path = _unique(_safe_output_path(f"{stamp}-{_slug(company)}-{_slug(role)}-answers.md", ".md"))

    lines = [
        f"# Application answers — {role} @ {company}",
        "",
        f"_Prepared {datetime.now().strftime('%Y-%m-%d %H:%M')}_",
    ]
    if job_url:
        lines += ["", f"Job posting: {job_url}"]
    lines += ["", "---", ""]

    for index, item in enumerate(answers, start=1):
        question = (item.get("question") or "").strip() or f"Question {index}"
        answer = (item.get("answer") or "").strip()
        notes = (item.get("notes") or "").strip()
        lines += [f"## {index}. {question}", "", answer, ""]
        if notes:
            lines += [f"> **Note:** {notes}", ""]

    path.write_text("\n".join(lines), encoding="utf-8")
    return f"Saved {_relative(path)} with {len(answers)} answer(s)."


# --------------------------------------------------------------------------- #
# Browsing what has been produced
# --------------------------------------------------------------------------- #


@mcp.tool(
    title="List generated documents",
    description="List the documents already generated for the user, newest first.",
)
def list_documents(limit: int = 25) -> str:
    files = sorted(
        (item for item in OUTPUT_DIR.iterdir() if item.is_file()),
        key=lambda item: item.stat().st_mtime,
        reverse=True,
    )[: max(1, min(int(limit), 100))]
    if not files:
        return "The output folder is empty."
    return "\n".join(
        f"- {item.name} ({item.stat().st_size} bytes, "
        f"{datetime.fromtimestamp(item.stat().st_mtime):%Y-%m-%d %H:%M})"
        for item in files
    )


@mcp.tool(
    title="Read a generated document",
    description="Read back a document previously saved in the output folder, so you can revise it.",
)
def read_document(filename: str) -> str:
    path = _safe_output_path(filename, ".md")
    if not path.exists():
        return f"{path.name} does not exist. Use list_documents to see what is available."
    if path.suffix.lower() == ".docx":
        try:
            from docx import Document
        except ImportError:
            return "python-docx is not installed; cannot read .docx."
        return "\n".join(p.text for p in Document(str(path)).paragraphs)
    return path.read_text(encoding="utf-8")


@mcp.tool(
    title="Log an application",
    description=(
        "Append an entry to the user's application log after helping with a job. "
        "Keeps a record of where they applied and what was submitted."
    ),
)
def log_application(
    company: str,
    role: str,
    job_url: str = "",
    status: str = "drafted",
    documents: list[str] | None = None,
    notes: str = "",
) -> str:
    entry = {
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "company": company,
        "role": role,
        "job_url": job_url,
        "status": status,
        "documents": documents or [],
        "notes": notes,
    }
    with APPLICATION_LOG.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return f"Logged {role} @ {company} ({status})."


@mcp.tool(
    title="Show the application history",
    description="Return recent entries from the application log.",
)
def list_applications(limit: int = 15) -> str:
    if not APPLICATION_LOG.exists():
        return "No applications logged yet."
    rows = [
        json.loads(line)
        for line in APPLICATION_LOG.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ][-max(1, min(int(limit), 100)) :]
    if not rows:
        return "No applications logged yet."
    return "\n".join(
        f"- {row['timestamp'][:10]} · {row.get('role', '?')} @ {row.get('company', '?')} "
        f"· {row.get('status', '?')}"
        for row in reversed(rows)
    )


if __name__ == "__main__":
    mcp.run(transport="stdio")
