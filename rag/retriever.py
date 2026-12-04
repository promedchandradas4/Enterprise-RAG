"""Retrieval: query rewrite -> hybrid search (vector + BM25) for both queries -> RRF fusion -> LLM rerank."""

import logging
from concurrent.futures import ThreadPoolExecutor

from pydantic import BaseModel, Field

from .config import Settings, get_settings
from .models import RetrievedChunk
from .store import KnowledgeStore, reciprocal_rank_fusion

log = logging.getLogger(__name__)

# Shared pool so the first search overlaps the query-rewrite LLM call.
_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="retrieve")


class RankOrder(BaseModel):
    order: list[int] = Field(description="Chunk ids, most relevant first")


def rewrite_query(question: str, history: list[dict] | None, settings: Settings) -> str:
    from .llm import chat

    recent = "\n".join(f"{m['role']}: {m['content']}" for m in (history or [])[-6:])
    prompt = f"""You are about to search a company knowledge base to answer the user's question.

Conversation so far:
{recent or "(none)"}

Current question: {question}

Rewrite the question as ONE short, specific search query that resolves pronouns and references
from the conversation and is most likely to surface the relevant content.
Respond ONLY with the query."""
    rewritten = chat([{"role": "user", "content": prompt}], model=settings.fast_model).strip().strip('"')
    return rewritten or question


def rerank(question: str, chunks: list[RetrievedChunk], settings: Settings) -> list[RetrievedChunk]:
    """LLM-rerank the top `rerank_candidates` chunks; anything beyond them keeps its fused order."""
    from .llm import structured

    head, tail = chunks[: settings.rerank_candidates], chunks[settings.rerank_candidates :]
    if len(head) <= 1:
        return chunks
    listing = "\n\n".join(f"# CHUNK ID: {i + 1}\n{c.text[: settings.rerank_chars]}" for i, c in enumerate(head))
    prompt = f"""You are a document re-ranker. Order ALL the chunks below by relevance to the question,
most relevant first. Include every chunk id exactly once.

Question: {question}

{listing}"""
    try:
        order = structured([{"role": "user", "content": prompt}], RankOrder, model=settings.fast_model).order
    except Exception as error:
        log.warning("Rerank failed, keeping fused order: %s", error)
        return chunks
    seen, ranked = set(), []
    for i in order:
        if 1 <= i <= len(head) and i not in seen:
            seen.add(i)
            ranked.append(head[i - 1])
    ranked += [c for i, c in enumerate(head, start=1) if i not in seen]  # anything the LLM dropped
    return ranked + tail


class Retriever:
    def __init__(self, store: KnowledgeStore, settings: Settings | None = None):
        self.store = store
        self.settings = settings or get_settings()

    def _search(self, query: str, role: str) -> list[list[RetrievedChunk]]:
        k = self.settings.retrieval_k
        lists = [self.store.vector_search(query, role, k)]
        if self.settings.enable_hybrid:
            lists.append(self.store.keyword_search(query, role, k))
        return lists

    def retrieve(
        self, question: str, role: str = "guest", history: list[dict] | None = None
    ) -> tuple[list[RetrievedChunk], str | None]:
        s = self.settings
        rewritten = None
        if s.enable_query_rewrite:
            first = _POOL.submit(self._search, question, role)  # runs while the rewrite call is in flight
            try:
                rewritten = rewrite_query(question, history, s)
            except Exception as error:
                log.warning("Query rewrite failed: %s", error)
            lists = first.result()
        else:
            lists = self._search(question, role)
        if rewritten and rewritten.lower() != question.lower():
            lists += self._search(rewritten, role)
        fused = reciprocal_rank_fusion(lists, k=s.rrf_k)[: s.retrieval_k]
        if s.enable_rerank:
            fused = rerank(question, fused, s)
        return fused[: s.final_k], rewritten
