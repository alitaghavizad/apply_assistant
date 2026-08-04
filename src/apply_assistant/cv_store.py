"""CV ingestion.

On startup the app looks for a CV in `cv/`, extracts its text once, and caches
it in `data/`. The cached text is what gets pinned into the agent's context and
what the documents MCP server reads.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from .config import Settings

SUPPORTED_SUFFIXES = (".pdf", ".docx", ".txt", ".md", ".markdown")

# Bare filenames that are scaffolding, not somebody's CV.
_IGNORED_STEMS = {"readme", ".gitkeep"}


class CVError(RuntimeError):
    """Raised when a CV file exists but cannot be read."""


@dataclass
class CVRecord:
    source_path: str
    source_name: str
    sha256: str
    ingested_at: str
    char_count: int
    text: str

    @property
    def preview(self) -> str:
        snippet = " ".join(self.text.split())
        return snippet[:280] + ("..." if len(snippet) > 280 else "")


# --------------------------------------------------------------------------- #
# Extraction
# --------------------------------------------------------------------------- #


def _extract_pdf(path: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise CVError("Reading PDF CVs needs `pypdf` (pip install -r requirements.txt).") from exc

    reader = PdfReader(str(path))
    pages = []
    for index, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        if text:
            pages.append(f"<!-- page {index} -->\n{text}")
    if not pages:
        raise CVError(
            f"No text could be extracted from {path.name}. "
            "If it is a scanned PDF, export a text-based PDF or save it as .docx/.txt."
        )
    return "\n\n".join(pages)


def _extract_docx(path: Path) -> str:
    try:
        import docx  # python-docx
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise CVError(
            "Reading .docx CVs needs `python-docx` (pip install -r requirements.txt)."
        ) from exc

    document = docx.Document(str(path))
    blocks: list[str] = []
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if not text:
            continue
        style = (paragraph.style.name or "").lower()
        if style.startswith("heading"):
            level = "".join(ch for ch in style if ch.isdigit()) or "2"
            blocks.append(f"{'#' * min(int(level) + 1, 6)} {text}")
        elif style.startswith("list"):
            blocks.append(f"- {text}")
        else:
            blocks.append(text)

    for table in document.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if cells:
                blocks.append(" | ".join(cells))

    if not blocks:
        raise CVError(f"{path.name} appears to be empty.")
    return "\n\n".join(blocks)


def _extract_plain(path: Path) -> str:
    for encoding in ("utf-8", "utf-8-sig", "cp1252", "latin-1"):
        try:
            text = path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            continue
        if text.strip():
            return text
        raise CVError(f"{path.name} is empty.")
    raise CVError(f"Could not decode {path.name}.")


def extract_text(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return _extract_pdf(path)
    if suffix == ".docx":
        return _extract_docx(path)
    if suffix in (".txt", ".md", ".markdown"):
        return _extract_plain(path)
    if suffix == ".doc":
        raise CVError("Legacy .doc files are not supported — save as .docx or PDF first.")
    raise CVError(f"Unsupported CV format: {suffix or path.name}")


# --------------------------------------------------------------------------- #
# Discovery + caching
# --------------------------------------------------------------------------- #


def discover_cv(cv_dir: Path) -> Path | None:
    """Return the most recently modified CV-looking file in `cv/`."""
    if not cv_dir.exists():
        return None
    candidates = [
        item
        for item in cv_dir.iterdir()
        if item.is_file()
        and item.suffix.lower() in SUPPORTED_SUFFIXES
        and item.stem.lower() not in _IGNORED_STEMS
        and not item.name.startswith("~$")
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda item: item.stat().st_mtime)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_cached(settings: Settings) -> CVRecord | None:
    cache = settings.cv_cache_file
    if not cache.exists():
        return None
    try:
        payload = json.loads(cache.read_text(encoding="utf-8"))
        return CVRecord(**payload)
    except (json.JSONDecodeError, TypeError, ValueError):
        return None


def _write_cache(settings: Settings, record: CVRecord) -> None:
    settings.cv_cache_file.write_text(
        json.dumps(asdict(record), indent=2, ensure_ascii=False), encoding="utf-8"
    )
    settings.cv_text_file.write_text(
        f"<!-- Extracted from {record.source_name} on {record.ingested_at} -->\n\n{record.text}\n",
        encoding="utf-8",
    )


def ingest(settings: Settings, path: Path, *, copy_into_cv_dir: bool = True) -> CVRecord:
    """Extract, cache and return the CV at `path`."""
    path = Path(path).expanduser().resolve()
    if not path.exists():
        raise CVError(f"No such file: {path}")

    if copy_into_cv_dir and path.parent != settings.cv_dir.resolve():
        destination = settings.cv_dir / path.name
        try:
            shutil.copy2(path, destination)
            path = destination.resolve()
        except OSError:
            pass  # keep reading from the original location

    record = CVRecord(
        source_path=str(path),
        source_name=path.name,
        sha256=_sha256(path),
        ingested_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        char_count=0,
        text="",
    )
    record.text = extract_text(path).strip()
    record.char_count = len(record.text)
    _write_cache(settings, record)
    return record


def load_or_ingest(settings: Settings) -> CVRecord | None:
    """Return the current CV, re-extracting only when the source file changed.

    Returns None when there is no CV yet — the UI then asks the user to pick one.
    """
    discovered = discover_cv(settings.cv_dir)
    cached = load_cached(settings)

    if discovered is None:
        # Cache still valid if its original source file is around.
        if cached and Path(cached.source_path).exists():
            return cached
        return None

    if (
        cached
        and cached.sha256 == _sha256(discovered)
        and settings.cv_text_file.exists()
    ):
        # Same bytes; keep the cached extraction but refresh the path.
        if cached.source_path != str(discovered):
            cached.source_path = str(discovered)
            cached.source_name = discovered.name
            _write_cache(settings, cached)
        return cached

    return ingest(settings, discovered, copy_into_cv_dir=False)
