"""Answer generation with numbered citations."""

import re

from .config import Settings, get_settings
from .llm import get_embedder
from .models import AnswerResult, Citation, RetrievedChunk
from .retriever import Retriever
from .store import KnowledgeStore

SYSTEM_PROMPT = """You are a precise, friendly assistant for {company}, answering employee and customer questions
from the company knowledge base.

Rules:
- Use ONLY the numbered sources below. Do not use outside knowledge about {company}.
- Cite every fact with its source number in square brackets, e.g. [1] or [2][3].
- If the sources do not contain the answer, say you don't know - never guess.
- Be accurate, complete and concise. Answer only what was asked.

Sources:
{context}"""


NO_RESULTS = (
    "I couldn't find anything about that in the documents you can access. "
    "Try different wording or a product or person's name. If you think you should "
    "have access to more, ask your manager or the knowledge-base admin."
)

# Anything in an answer that makes the reader's browser fetch a URL the model chose (an image,
# <img>/<video poster>/<svg><image>/srcset, a CSS url() inside a tag) could be used by a poisoned
# document to send data out. Answers are plain prose with citations, so: drop every HTML tag and
# remove inline Markdown images (also with nested brackets in the alt text), and turn any other
# image syntax (reference-style ![x][r]) into plain bracketed text that never loads anything.
_HTML_TAG = re.compile(r"</?[A-Za-z][^>]*>")
_MARKDOWN_IMAGE = re.compile(r"!\[(?:[^\[\]]|\[[^\]]*\])*\]\([^)]*\)")


def strip_images(text: str) -> str:
    text = _MARKDOWN_IMAGE.sub("", _HTML_TAG.sub("", text))
    return text.replace("![", "[")


def format_context(chunks: list[RetrievedChunk]) -> str:
    return "\n\n".join(f"[{i}] (source: {c.source})\n{c.text}" for i, c in enumerate(chunks, start=1))


_CITE_GROUP = re.compile(r"\[(\d+(?:\s*(?:,|-|–)\s*\d+)*)\]")


def _cited_numbers(answer: str) -> set[int]:
    """Understands [1], [1][3], [1, 3] and [2-4]."""
    found: set[int] = set()
    for group in _CITE_GROUP.findall(answer):
        for part in re.split(r"\s*,\s*", group):
            bounds = re.split(r"\s*[-–]\s*", part)
            try:
                lo, hi = int(bounds[0]), int(bounds[-1])
            except ValueError:  # model-generated numbers may exceed Python's safe conversion limit
                continue
            if abs(hi - lo) <= 50:  # ignore absurd ranges, in either direction
                found.update(range(min(lo, hi), max(lo, hi) + 1))
    return found


def build_citations(answer: str, chunks: list[RetrievedChunk]) -> list[Citation]:
    used = sorted(n for n in _cited_numbers(answer) if 1 <= n <= len(chunks))
    return [
        Citation(
            number=n,
            source=chunks[n - 1].source,
            title=chunks[n - 1].metadata.get("title", ""),
            snippet=chunks[n - 1].text[:300],
        )
        for n in used
    ]


def clean_history(history: list[dict] | None, max_turns: int = 10, max_chars: int = 4000) -> list[dict]:
    """Keep only user/assistant text turns. Callers may not inject `system` messages,
    tool calls or huge payloads. Also flattens Gradio 6 content parts to plain text."""
    out: list[dict] = []
    for m in history or []:
        if not isinstance(m, dict) or m.get("role") not in ("user", "assistant"):
            continue
        content = m.get("content", "")
        if isinstance(content, list):
            content = " ".join(p["text"] for p in content if isinstance(p, dict) and isinstance(p.get("text"), str))
        if not isinstance(content, str) or not content.strip():
            continue
        out.append({"role": m["role"], "content": content[:max_chars]})
    return out[-max_turns:]


class RAGEngine:
    """The public entry point: `engine.answer(question, role, history)`."""

    def __init__(self, settings: Settings | None = None, store: KnowledgeStore | None = None):
        self.settings = settings or get_settings()
        self.store = store or KnowledgeStore(self.settings, get_embedder(self.settings))
        self.retriever = Retriever(self.store, self.settings)

    def retrieve(self, question: str, role: str = "guest", history: list[dict] | None = None):
        return self.retriever.retrieve(question, role, clean_history(history))

    def answer(self, question: str, role: str = "guest", history: list[dict] | None = None) -> AnswerResult:
        from .llm import chat

        history = clean_history(history)
        chunks, rewritten = self.retriever.retrieve(question, role, history)
        if not chunks:
            return AnswerResult(
                answer=NO_RESULTS,
                rewritten_query=rewritten,
            )
        system = SYSTEM_PROMPT.format(company=self.settings.company_name, context=format_context(chunks))
        messages = [{"role": "system", "content": system}] + history + [{"role": "user", "content": question}]
        text = strip_images(chat(messages))
        return AnswerResult(
            answer=text, citations=build_citations(text, chunks), chunks=chunks, rewritten_query=rewritten
        )
