"""REST API for the RAG engine.

    uvicorn api.main:app --port 8000
    open http://localhost:8000/docs

Authentication: send `X-API-Key`. The key decides the caller's role (and so what they can read),
configured with API_KEYS in .env. With no API_KEYS the API refuses every request unless
DEV_MODE=true, in which case it trusts the `role` field in the request body - never deploy like that.
"""

import hmac
import logging
import re
import threading
import time
import uuid
from collections import deque
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field

from rag import __version__
from rag.access import ROLES
from rag.answer import RAGEngine
from rag.config import get_settings
from rag.ingest import IngestBusy, ingest
from rag.logging_conf import setup_logging
from rag.models import AnswerResult

setup_logging()
log = logging.getLogger("api")
settings = get_settings()
app = FastAPI(title="Enterprise RAG API", version=__version__)
_engine: RAGEngine | None = None
_engine_lock = threading.Lock()
_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")


def engine() -> RAGEngine:
    global _engine
    if _engine is None:
        with _engine_lock:  # sync endpoints run in a thread pool: build exactly one engine
            if _engine is None:
                _engine = RAGEngine(settings)
    return _engine


class HistoryMessage(BaseModel):
    role: Literal["user", "assistant"]  # callers can never inject a `system` message
    content: str = Field(max_length=4000)


class QueryRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    history: list[HistoryMessage] = Field(default_factory=list, max_length=20)
    role: str | None = Field(default=None, description="Only used when DEV_MODE=true and no API_KEYS are set")


class Caller(BaseModel):
    role: str
    authenticated: bool


def _lookup_key(key: str) -> str | None:
    # constant-time compare against every configured key
    match = None
    for candidate, role in settings.api_keys.items():
        if hmac.compare_digest(candidate.encode(), key.encode()):
            match = role
    return match


def caller(x_api_key: str | None = Header(default=None)) -> Caller:
    if settings.api_keys:
        # An accidentally configured empty key must never authenticate an omitted header.
        if not x_api_key or not x_api_key.strip():
            raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key")
        role = _lookup_key(x_api_key)
        if not role:
            raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key")
        return Caller(role=role.strip().lower(), authenticated=True)  # "Admin" in API_KEYS == "admin"
    if settings.dev_mode:
        return Caller(role="guest", authenticated=False)
    raise HTTPException(status_code=503, detail="API_KEYS is not configured (set DEV_MODE=true for local testing)")


_hits: dict[str, deque] = {}
_hits_lock = threading.Lock()


def rate_limited_caller(
    request: Request,
    who: Caller = Depends(caller),
    x_api_key: str | None = Header(default=None),
) -> Caller:
    """Per-key sliding window (per client IP in dev mode). Runs AFTER authentication, so an attacker
    can't fill memory with buckets for made-up keys. In-process only: use Redis or your gateway
    when running several replicas."""
    limit = settings.rate_limit_per_min
    if limit <= 0:
        return who
    bucket = x_api_key if who.authenticated else f"ip:{request.client.host if request.client else 'unknown'}"
    now = time.monotonic()
    with _hits_lock:
        if len(_hits) > 1024:  # forget clients idle for over a minute so the dict stays bounded
            for key in [k for k, w in _hits.items() if not w or now - w[-1] > 60]:
                del _hits[key]
        window = _hits.setdefault(bucket, deque())
        while window and now - window[0] > 60:
            window.popleft()
        if len(window) >= limit:
            raise HTTPException(
                status_code=429, detail="Too many requests. Try again in a minute.", headers={"Retry-After": "60"}
            )
        window.append(now)
    return who


@app.middleware("http")
async def request_log(request: Request, call_next):
    incoming = request.headers.get("x-request-id", "")
    request_id = incoming if _REQUEST_ID.fullmatch(incoming) else uuid.uuid4().hex[:12]
    started = time.perf_counter()
    response = await call_next(request)
    log.info(
        "%s %s %s %.0fms id=%s",
        request.method,
        request.url.path,
        response.status_code,
        (time.perf_counter() - started) * 1000,
        request_id,
    )
    response.headers["x-request-id"] = request_id
    return response


@app.get("/health")
def health():
    return {"status": "ok", "version": __version__}


@app.post("/query", response_model=AnswerResult)
def query(body: QueryRequest, who: Caller = Depends(rate_limited_caller)):
    role = who.role
    if not who.authenticated and body.role:
        if body.role not in ROLES:
            raise HTTPException(status_code=400, detail=f"Unknown role. Use one of {ROLES}")
        role = body.role
    log.info("query role=%s chars=%d turns=%d", role, len(body.question), len(body.history))  # no raw text: PII
    try:
        return engine().answer(body.question, role=role, history=[m.model_dump() for m in body.history])
    except Exception:
        log.exception("query failed")
        raise HTTPException(status_code=502, detail="The language model is unavailable. Please try again.") from None


@app.post("/ingest")
def run_ingest(rebuild: bool = False, who: Caller = Depends(rate_limited_caller)):
    if settings.api_keys and who.role != "admin":  # no keys -> caller() already required DEV_MODE
        raise HTTPException(status_code=403, detail="Only admins can trigger ingestion")
    try:
        return ingest(settings, engine().store, rebuild=rebuild)
    except IngestBusy as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except (FileNotFoundError, ValueError) as error:  # bad KB_PATH or FOLDER_ACCESS: tell the admin
        raise HTTPException(status_code=500, detail=str(error)) from error
