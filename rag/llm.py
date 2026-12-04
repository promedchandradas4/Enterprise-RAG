"""Thin wrappers around the LLM and embedding providers, with retries.

Any OpenAI-compatible endpoint works: set LLM_BASE_URL for Groq, Ollama, OpenRouter, Azure, etc.
Structured outputs use JSON mode + Pydantic validation, which every major provider supports.
"""

import hashlib
import json
import logging
import math
import re
from functools import lru_cache
from typing import TypeVar

from openai import APIConnectionError, InternalServerError, NotFoundError, OpenAI, RateLimitError
from pydantic import BaseModel, ValidationError
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from .config import Settings, get_settings

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

# Retry only what can succeed on a second try. A bad key (401), a bad request (400) or a
# missing model (404) fails immediately instead of hanging the request for a minute.
TRANSIENT = (RateLimitError, APIConnectionError, InternalServerError, ValidationError)  # incl. APITimeoutError

_retry = retry(
    wait=wait_exponential(multiplier=1, min=1, max=8),
    stop=stop_after_attempt(4),
    retry=retry_if_exception_type(TRANSIENT),
    reraise=True,
)


@lru_cache
def _client(base_url: str | None, api_key: str) -> OpenAI:
    # tenacity owns retries (SDK default max_retries=2 would multiply them); SDK default timeout is 600s
    return OpenAI(base_url=base_url, api_key=api_key or None, timeout=60.0, max_retries=0)


def client(settings: Settings | None = None) -> OpenAI:
    s = settings or get_settings()
    return _client(s.llm_base_url, s.openai_api_key)


_warned_models: set[str] = set()


def _complete(s: Settings, model: str, **kwargs):
    """Run a chat completion. If `model` does not exist (retired or mistyped in .env), fall back
    to LLM_MODEL once with a loud warning instead of silently losing rewrite/rerank/chunking."""
    try:
        return client(s).chat.completions.create(model=model, **kwargs)
    except NotFoundError as error:
        if model == s.llm_model:
            raise
        if model not in _warned_models:
            _warned_models.add(model)
            log.warning("Model %r was not found (%s). Falling back to LLM_MODEL=%r. "
                        "Update FAST_MODEL in .env.", model, error, s.llm_model)
        return client(s).chat.completions.create(model=s.llm_model, **kwargs)


@_retry
def chat(messages: list[dict], model: str | None = None, temperature: float | None = None) -> str:
    s = get_settings()
    kwargs: dict = {"messages": messages}
    if temperature is not None:
        kwargs["temperature"] = temperature
    response = _complete(s, model or s.llm_model, **kwargs)
    return response.choices[0].message.content or ""


def _extract_json(text: str) -> str:
    text = text.strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fenced:
        return fenced.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    return text[start : end + 1] if start != -1 and end != -1 else text


@_retry
def structured(messages: list[dict], schema: type[T], model: str | None = None) -> T:
    """Ask the model for JSON matching `schema` and validate it."""
    s = get_settings()
    instruction = (
        "Respond ONLY with a JSON object that matches this JSON schema:\n"
        + json.dumps(schema.model_json_schema())
    )
    msgs = [{"role": "system", "content": instruction}] + messages
    response = _complete(
        s, model or s.fast_model, messages=msgs, response_format={"type": "json_object"}
    )
    raw = response.choices[0].message.content or "{}"
    try:
        return schema.model_validate_json(_extract_json(raw))
    except ValidationError as error:
        log.warning("Structured output failed validation, retrying: %s", error)
        raise


# ---------------------------------------------------------------- embeddings


class Embedder:
    def embed(self, texts: list[str]) -> list[list[float]]:
        raise NotImplementedError


class OpenAIEmbedder(Embedder):
    def __init__(self, settings: Settings):
        self.settings = settings
        self.client = _client(settings.embedding_base_url or settings.llm_base_url, settings.openai_api_key)

    @_retry
    def _batch(self, texts: list[str]) -> list[list[float]]:
        data = self.client.embeddings.create(model=self.settings.embedding_model, input=texts).data
        return [d.embedding for d in data]

    def embed(self, texts: list[str]) -> list[list[float]]:
        size = self.settings.embedding_batch_size
        vectors: list[list[float]] = []
        for i in range(0, len(texts), size):
            vectors.extend(self._batch(texts[i : i + size]))
        return vectors


class HashEmbedder(Embedder):
    """Deterministic, offline bag-of-words hashing embedder.
    Only meant for tests and demos without an API key - quality is far below a real model."""

    def __init__(self, dimension: int = 512):
        self.dimension = dimension

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            vec = [0.0] * self.dimension
            for token in re.findall(r"[a-z0-9]+", text.lower()):
                bucket = int(hashlib.md5(token.encode()).hexdigest(), 16) % self.dimension
                vec[bucket] += 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            vectors.append([v / norm for v in vec])
        return vectors


def get_embedder(settings: Settings | None = None) -> Embedder:
    s = settings or get_settings()
    if s.embedding_provider == "hash":
        return HashEmbedder()
    return OpenAIEmbedder(s)
