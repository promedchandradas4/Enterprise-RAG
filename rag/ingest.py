"""Incremental ingestion. Only new or changed files are re-chunked and re-embedded;
files removed from the knowledge base are removed from the index.

    python -m rag.ingest            # incremental
    python -m rag.ingest --rebuild  # wipe the index and rebuild everything

Run the CLI while the chat UI and the API are stopped: another process holding the same Chroma
index will not see the new data and can fail until it restarts. While the API is running, use
POST /ingest instead (one ingestion at a time per process; concurrent calls get 409).
"""

import argparse
import logging
import threading
import time
from pathlib import Path

from .access import level_for_path
from .chunking import chunk_documents
from .config import Settings, get_settings
from .llm import get_embedder
from .loaders import load_documents
from .logging_conf import setup_logging
from .store import KnowledgeStore

log = logging.getLogger(__name__)
_INGEST_LOCK = threading.Lock()  # one ingestion at a time per process


class IngestBusy(RuntimeError):
    pass


def ingest(settings: Settings | None = None, store: KnowledgeStore | None = None, rebuild: bool = False) -> dict:
    if not _INGEST_LOCK.acquire(blocking=False):
        raise IngestBusy("Ingestion is already running")
    try:
        return _ingest(settings or get_settings(), store, rebuild)
    finally:
        _INGEST_LOCK.release()


def _ingest(settings: Settings, store: KnowledgeStore | None, rebuild: bool) -> dict:
    store = store or KnowledgeStore(settings, get_embedder(settings))
    started = time.perf_counter()

    documents = load_documents(settings)  # load BEFORE any destructive step
    indexed = store.indexed_hashes()
    # Access policy can change without any file bytes changing. Apply it before provider
    # calls so a failed embedding request cannot leave newly restricted text public.
    store.update_access_levels({
        source: int(level_for_path(Path(source), settings.folder_access, settings.default_access))
        for source in indexed
    })
    if rebuild:
        indexed = {}
    current = {d.source: d.sha256 for d in documents}

    removed = [s for s in indexed if s not in current]
    changed = [d for d in documents if d.source in indexed and indexed[d.source] != d.sha256]
    new = [d for d in documents if d.source not in indexed]
    to_index = changed + new

    # 1) chunk + embed (network, can fail) while the old index is still intact
    chunks = chunk_documents(to_index, settings) if to_index else []
    vectors = store.embed_chunks(chunks)

    # 2) only now mutate the index (local, fast)
    if rebuild:
        store.reset()
    elif removed or changed:
        store.delete_sources(removed + [d.source for d in changed])
    store.add_chunks(chunks, vectors)

    stats = {
        "documents": len(documents),
        "new": len(new),
        "changed": len(changed),
        "removed": len(removed),
        "unchanged": len(documents) - len(to_index),
        "chunks_added": len(chunks),
        "total_chunks": store.count(),
        "seconds": round(time.perf_counter() - started, 2),
    }
    log.info("Ingestion complete: %s", stats)
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Index the knowledge base. Stop app.py and the API first, or use POST /ingest while the API runs."
    )
    parser.add_argument("--rebuild", action="store_true", help="Drop the index and rebuild from scratch")
    args = parser.parse_args()
    setup_logging()
    stats = ingest(rebuild=args.rebuild)
    print(stats)


if __name__ == "__main__":
    main()
