"""Load documents of several formats from the knowledge base folder."""

import hashlib
import logging
from pathlib import Path

from .access import level_for_path
from .config import Settings
from .models import Document

log = logging.getLogger(__name__)

SUPPORTED = {".md", ".markdown", ".txt", ".pdf", ".docx"}


def _read_pdf(path: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    return "\n\n".join(page.extract_text() or "" for page in reader.pages)


def _read_docx(path: Path) -> str:
    import docx  # python-docx

    document = docx.Document(str(path))
    parts = [p.text for p in document.paragraphs if p.text.strip()]
    for table in document.tables:
        for row in table.rows:
            parts.append(" | ".join(cell.text.strip() for cell in row.cells))
    return "\n".join(parts)


def read_text(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return _read_pdf(path)
    if suffix == ".docx":
        return _read_docx(path)
    return path.read_text(encoding="utf-8", errors="replace")


def _title(path: Path, text: str) -> str:
    """File names in a knowledge base are usually the most specific title ("Alex Chen",
    "Contract with Roadway..."); fall back to the first heading for generic names."""
    if path.stem.lower() not in {"readme", "index", "document", "untitled"}:
        return path.stem
    for line in text.splitlines():
        if line.strip().startswith("# "):
            return line.strip()[2:].strip()
    return path.stem


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


def iter_files(root: Path):
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.suffix.lower() in SUPPORTED and not path.name.startswith("."):
            yield path


def load_document(path: Path, settings: Settings) -> Document | None:
    root = settings.knowledge_base_path
    try:
        resolved = path.resolve()
        relative = resolved.relative_to(root.resolve())
    except ValueError:  # symlink pointing outside the knowledge base: never read or index it
        log.warning("Skipping %s: resolves outside the knowledge base", path)
        return None
    try:
        # Read the path that passed the boundary check, not a link that can be retargeted.
        text = read_text(resolved)
        digest = file_hash(resolved)
    except Exception as error:  # a broken file must not stop the whole ingestion
        log.warning("Could not read %s: %s", path, error)
        return None
    if not text.strip():
        log.warning("Skipping empty document %s", path)
        return None
    level = level_for_path(relative, settings.folder_access, settings.default_access)
    return Document(
        source=relative.as_posix(),
        doc_type=relative.parts[0] if len(relative.parts) > 1 else "general",
        title=_title(resolved, text),
        text=text,
        sha256=digest,
        access_level=int(level),
    )


def load_documents(settings: Settings) -> list[Document]:
    root = settings.knowledge_base_path
    if not root.exists():
        raise FileNotFoundError(f"Knowledge base folder not found: {root}")
    # Aliases to an in-root file must not create duplicate chunk IDs during ingestion.
    by_source = {d.source: d for d in (load_document(p, settings) for p in iter_files(root)) if d}
    documents = list(by_source.values())
    log.info("Loaded %d documents from %s", len(documents), root)
    return documents
