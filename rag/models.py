"""Data models shared across the pipeline."""

from pydantic import BaseModel, Field

from .access import AccessLevel


class Document(BaseModel):
    source: str  # path relative to the knowledge base, with forward slashes
    doc_type: str  # first folder, e.g. "contracts"
    title: str
    text: str
    sha256: str
    access_level: int


class Chunk(BaseModel):
    id: str
    text: str
    source: str
    doc_type: str
    title: str
    headline: str = ""
    access_level: int
    chunk_index: int
    sha256: str  # hash of the parent document, used for incremental re-indexing

    def metadata(self) -> dict:
        return {
            "source": self.source,
            "doc_type": self.doc_type,
            "title": self.title,
            "headline": self.headline,
            "access_level": self.access_level,
            "chunk_index": self.chunk_index,
            "sha256": self.sha256,
        }


class RetrievedChunk(BaseModel):
    id: str
    text: str
    metadata: dict
    score: float = 0.0

    @property
    def source(self) -> str:
        return self.metadata.get("source", "unknown")

    @property
    def access_level(self) -> int:
        level = self.metadata.get("access_level")
        if (
            isinstance(level, int)
            and not isinstance(level, bool)
            and AccessLevel.PUBLIC <= level <= AccessLevel.RESTRICTED
        ):
            return level
        return int(AccessLevel.RESTRICTED)  # missing or malformed level fails closed


class Citation(BaseModel):
    number: int
    source: str
    title: str
    snippet: str


class AnswerResult(BaseModel):
    answer: str
    citations: list[Citation] = Field(default_factory=list)
    chunks: list[RetrievedChunk] = Field(default_factory=list)
    rewritten_query: str | None = None
