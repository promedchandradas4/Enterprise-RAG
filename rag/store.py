"""Vector store (Chroma) + keyword index (BM25), with access filtering and incremental updates."""

import re
import threading

from chromadb import PersistentClient
from rank_bm25 import BM25Okapi

from .access import allowed, chroma_filter
from .config import Settings
from .llm import Embedder
from .models import Chunk, RetrievedChunk

def tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


class KnowledgeStore:
    def __init__(self, settings: Settings, embedder: Embedder):
        self.settings = settings
        self.embedder = embedder
        settings.vector_db_path.mkdir(parents=True, exist_ok=True)
        self.client = PersistentClient(path=str(settings.vector_db_path))
        self.collection = self.client.get_or_create_collection(
            settings.collection_name, metadata={"hnsw:space": "cosine"}
        )
        self._bm25: BM25Okapi | None = None
        self._bm25_rows: list[RetrievedChunk] = []
        self._lock = threading.Lock()

    # ------------------------------------------------------------ writing

    def indexed_hashes(self) -> dict[str, str]:
        """source -> document hash for everything currently indexed."""
        data = self.collection.get(include=["metadatas"])
        return {m["source"]: m["sha256"] for m in data["metadatas"] or []}

    def update_access_levels(self, levels: dict[str, int]) -> None:
        """Apply ACL changes to existing chunks without re-embedding their text."""
        if not levels:
            return
        data = self.collection.get(include=["metadatas"])
        updates = [
            (chunk_id, {**metadata, "access_level": levels[metadata["source"]]})
            for chunk_id, metadata in zip(data["ids"], data["metadatas"] or [])
            if metadata.get("source") in levels and metadata.get("access_level") != levels[metadata["source"]]
        ]
        try:
            for start in range(0, len(updates), 200):
                batch = updates[start : start + 200]
                self.collection.update(ids=[i for i, _ in batch], metadatas=[m for _, m in batch])
        finally:
            if updates:
                self._invalidate()

    def delete_sources(self, sources: list[str]) -> None:
        for source in sources:
            self.collection.delete(where={"source": source})
        self._invalidate()

    def embed_chunks(self, chunks: list[Chunk]) -> list[list[float]]:
        """Embed everything first; nothing in the index changes if this raises."""
        return self.embedder.embed([c.text for c in chunks]) if chunks else []

    def add_chunks(self, chunks: list[Chunk], vectors: list[list[float]]) -> None:
        """Store chunks with vectors from embed_chunks() (embed first, then write)."""
        if not chunks:
            return
        batch = 200
        for i in range(0, len(chunks), batch):
            part = chunks[i : i + batch]
            self.collection.upsert(
                ids=[c.id for c in part],
                embeddings=vectors[i : i + batch],
                documents=[c.text for c in part],
                metadatas=[c.metadata() for c in part],
            )
        self._invalidate()

    def reset(self) -> None:
        self.client.delete_collection(self.settings.collection_name)
        self.collection = self.client.get_or_create_collection(
            self.settings.collection_name, metadata={"hnsw:space": "cosine"}
        )
        self._invalidate()

    def count(self) -> int:
        return self.collection.count()

    # ------------------------------------------------------------ reading

    def _invalidate(self) -> None:
        with self._lock:
            self._bm25 = None
            self._bm25_rows = []

    def _bm25_snapshot(self) -> tuple[BM25Okapi | None, list[RetrievedChunk]]:
        """Build the index if needed and return (index, rows) as ONE consistent pair.
        Callers must use the returned locals, never self._bm25 / self._bm25_rows, so a
        concurrent ingest (which calls _invalidate) can't swap the data mid-search."""
        with self._lock:
            if self._bm25 is None:
                data = self.collection.get(include=["documents", "metadatas"])
                self._bm25_rows = [
                    RetrievedChunk(id=i, text=d, metadata=m)
                    for i, d, m in zip(data["ids"], data["documents"] or [], data["metadatas"] or [])
                ]
                # Only use placeholders when the entire corpus lacks an ASCII vocabulary.
                corpus = [tokenize(r.text) for r in self._bm25_rows]
                self._bm25 = BM25Okapi(corpus if any(corpus) else [[""]] * max(len(corpus), 1))
            return self._bm25, self._bm25_rows

    def vector_search(self, query: str, role: str, k: int) -> list[RetrievedChunk]:
        total = self.count()  # one round-trip instead of two
        if total == 0:
            return []
        vector = self.embedder.embed([query])[0]
        result = self.collection.query(
            query_embeddings=[vector],
            n_results=min(k, total),
            where=chroma_filter(role),
            include=["documents", "metadatas", "distances"],
        )
        return [
            RetrievedChunk(id=i, text=d, metadata=m, score=1 - dist)
            for i, d, m, dist in zip(
                result["ids"][0], result["documents"][0], result["metadatas"][0], result["distances"][0]
            )
        ]

    def keyword_search(self, query: str, role: str, k: int) -> list[RetrievedChunk]:
        bm25, rows = self._bm25_snapshot()
        if not rows:
            return []
        scores = bm25.get_scores(tokenize(query))
        out: list[RetrievedChunk] = []
        for i in sorted(range(len(scores)), key=scores.__getitem__, reverse=True):
            if scores[i] <= 0 or len(out) >= k:
                break
            if allowed(rows[i].access_level, role):
                out.append(rows[i].model_copy(update={"score": float(scores[i])}))
        return out

def reciprocal_rank_fusion(result_lists: list[list[RetrievedChunk]], k: int = 60) -> list[RetrievedChunk]:
    """Combine several ranked lists. Robust to the very different score scales of BM25 and cosine."""
    scores: dict[str, float] = {}
    by_id: dict[str, RetrievedChunk] = {}
    for results in result_lists:
        for rank, chunk in enumerate(results):
            scores[chunk.id] = scores.get(chunk.id, 0.0) + 1.0 / (k + rank + 1)
            by_id.setdefault(chunk.id, chunk)
    ordered = sorted(scores, key=scores.get, reverse=True)
    return [by_id[i].model_copy(update={"score": scores[i]}) for i in ordered]
