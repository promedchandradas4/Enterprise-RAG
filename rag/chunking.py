"""Chunking strategies.

- semantic (default): splits on markdown structure (headings -> paragraphs -> sentences),
  packs pieces up to CHUNK_SIZE characters with CHUNK_OVERLAP, and prefixes each chunk with
  the document title and its section heading so every chunk is self-describing. Free and fast.
- llm: the week-5 "pro" approach - an LLM splits the document and writes a headline and summary
  for each chunk. Better recall on hard questions, but costs one LLM call per document.
"""

import logging
import re
from concurrent.futures import ThreadPoolExecutor

from pydantic import BaseModel, Field

from .config import Settings
from .models import Chunk, Document

log = logging.getLogger(__name__)

HEADING = re.compile(r"^(#{1,6})\s+(.*)$")


def _sections(text: str) -> list[tuple[str, str]]:
    """Split markdown into (heading, body) sections."""
    sections: list[tuple[str, str]] = []
    heading, buffer = "", []
    for line in text.splitlines():
        match = HEADING.match(line.strip())
        if match:
            if "".join(buffer).strip():
                sections.append((heading, "\n".join(buffer).strip()))
            heading, buffer = match.group(2).strip(), []
        else:
            buffer.append(line)
    if "".join(buffer).strip():
        sections.append((heading, "\n".join(buffer).strip()))
    return sections or [("", text.strip())]


def _split_long(text: str, size: int) -> list[str]:
    """Break text that is longer than `size` on paragraphs, then sentences, then hard cuts."""
    if len(text) <= size:
        return [text]
    pieces: list[str] = []
    for paragraph in re.split(r"\n\s*\n", text):
        if len(paragraph) <= size:
            pieces.append(paragraph)
            continue
        for sentence in re.split(r"(?<=[.!?])\s+", paragraph):
            while len(sentence) > size:
                pieces.append(sentence[:size])
                sentence = sentence[size:]
            pieces.append(sentence)
    return [p for p in pieces if p.strip()]


def _pack(pieces: list[str], size: int, overlap: int) -> list[str]:
    chunks: list[str] = []
    current = ""
    for piece in pieces:
        candidate = f"{current}\n\n{piece}".strip() if current else piece
        if len(candidate) <= size:
            current = candidate
            continue
        if current:
            chunks.append(current)
            tail = current[-overlap:] if overlap else ""
            # start the overlap at a word boundary
            tail = tail[tail.find(" ") + 1 :] if " " in tail else tail
            if len(tail) + 2 + len(piece) > size:  # no room for overlap: keep the chunk within `size`
                tail = ""
            current = f"{tail}\n\n{piece}".strip() if tail else piece
        else:
            current = piece
    if current.strip():
        chunks.append(current)
    return chunks


def semantic_chunks(document: Document, size: int, overlap: int) -> list[Chunk]:
    chunks: list[Chunk] = []
    for heading, body in _sections(document.text):
        for text in _pack(_split_long(body, size), size, overlap):
            header = f"{document.title}" + (f" > {heading}" if heading and heading != document.title else "")
            chunks.append(_make_chunk(document, len(chunks), f"[{header}]\n{text}", heading))
    return chunks


def _make_chunk(document: Document, index: int, text: str, headline: str) -> Chunk:
    return Chunk(
        id=f"{document.source}::{index}",
        text=text,
        source=document.source,
        doc_type=document.doc_type,
        title=document.title,
        headline=headline,
        access_level=document.access_level,
        chunk_index=index,
        sha256=document.sha256,
    )


# ------------------------------------------------------------------ LLM chunking


class LLMChunk(BaseModel):
    headline: str = Field(description="A brief heading for this chunk, a few words, likely to match a query")
    summary: str = Field(description="A few sentences summarizing the chunk to answer common questions")
    original_text: str = Field(description="The original text of this chunk, exactly as is")


class LLMChunks(BaseModel):
    chunks: list[LLMChunk]


def _llm_prompt(document: Document, average: int) -> str:
    how_many = len(document.text) // average + 1
    return f"""You split a document into overlapping chunks for a company knowledge base.
Document type: {document.doc_type}
Source: {document.source}

Return the entire document across the chunks - leave nothing out. Aim for about {how_many} chunks,
with ~25% overlap between neighbours. For each chunk give a headline, a summary and the original text.

Document:
{document.text}"""


def llm_chunks(document: Document, settings: Settings) -> list[Chunk]:
    from .llm import structured

    result = structured(
        [{"role": "user", "content": _llm_prompt(document, max(settings.chunk_size // 2, 200))}],
        LLMChunks,
        model=settings.fast_model,
    )
    return [
        _make_chunk(
            document,
            i,
            f"[{document.title} > {c.headline}]\n{c.summary}\n\n{c.original_text}",
            c.headline,
        )
        for i, c in enumerate(result.chunks)
    ]


def chunk_documents(documents: list[Document], settings: Settings) -> list[Chunk]:
    if settings.chunking_mode == "llm":

        def safe(doc: Document) -> list[Chunk]:
            try:
                return llm_chunks(doc, settings)
            except Exception as error:  # fall back so one bad call never loses a document
                log.warning("LLM chunking failed for %s (%s); using semantic chunking", doc.source, error)
                return semantic_chunks(doc, settings.chunk_size, settings.chunk_overlap)

        with ThreadPoolExecutor(max_workers=settings.ingest_workers) as pool:
            results = list(pool.map(safe, documents))
        return [c for chunks in results for c in chunks]
    return [c for d in documents for c in semantic_chunks(d, settings.chunk_size, settings.chunk_overlap)]
