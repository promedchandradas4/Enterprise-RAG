"""Offline regressions for access-policy updates and malformed index/provider data."""

import pytest
from pydantic import ValidationError

from rag.access import AccessLevel, allowed
from rag.answer import build_citations
from rag.config import Settings
from rag.ingest import ingest
from rag.llm import HashEmbedder
from rag.models import RetrievedChunk


def _assert_company_restricted(store):
    for search in (store.vector_search, store.keyword_search):
        assert not any(c.source.startswith("company/") for c in search("Avery Lancaster", "guest", 10))
        assert any(c.source.startswith("company/") for c in search("Avery Lancaster", "hr", 10))


def test_access_policy_change_updates_unchanged_documents(settings, store, monkeypatch):
    ingest(settings, store)
    before = store.indexed_hashes()
    assert store.keyword_search("Avery Lancaster", "guest", 10)  # warm the cached keyword index
    settings.folder_access["company"] = "restricted"

    def unexpected_embedding(texts):
        pytest.fail("An ACL-only change must not call the embedding provider")

    with monkeypatch.context() as patch:
        patch.setattr(store.embedder, "embed", unexpected_embedding)
        stats = ingest(settings, store)

    assert stats["unchanged"] == 4 and stats["chunks_added"] == 0
    assert store.indexed_hashes() == before
    _assert_company_restricted(store)


@pytest.mark.parametrize("rebuild", [False, True])
def test_tighter_access_survives_embedding_failure(settings, store, kb, monkeypatch, rebuild):
    ingest(settings, store)
    before = store.indexed_hashes()
    assert store.keyword_search("Avery Lancaster", "guest", 10)
    settings.folder_access["company"] = "restricted"
    (kb / "products" / "Carllm.md").write_text("Carllm now covers motorbikes.", encoding="utf-8")

    def unavailable(chunks):
        raise RuntimeError("provider unavailable")

    monkeypatch.setattr(store, "embed_chunks", unavailable)
    with pytest.raises(RuntimeError, match="provider unavailable"):
        ingest(settings, store, rebuild=rebuild)

    assert store.indexed_hashes() == before
    _assert_company_restricted(store)


def test_default_policy_change_refreshes_unmapped_folder(settings, store, kb):
    (kb / "misc").mkdir()
    (kb / "misc" / "memo.md").write_text("A private research memo about zeppelins.", encoding="utf-8")
    settings.default_access = "public"
    ingest(settings, store)
    assert any(c.source == "misc/memo.md" for c in store.keyword_search("zeppelins", "guest", 10))

    settings.default_access = "restricted"
    ingest(settings, store)
    for search in (store.vector_search, store.keyword_search):
        assert not any(c.source == "misc/memo.md" for c in search("zeppelins", "guest", 10))


@pytest.mark.parametrize("level", [-1, 4, "0", False])
def test_invalid_access_metadata_cannot_be_retrieved_as_public(store, level):
    store.collection.upsert(
        ids=["invalid"],
        embeddings=HashEmbedder().embed(["secret payroll"]),
        documents=["secret payroll"],
        metadatas=[{"source": "invalid.md", "sha256": "h", "access_level": level}],
    )
    for search in (store.vector_search, store.keyword_search):
        assert not search("secret payroll", "guest", 5)


@pytest.mark.parametrize("level", [None, -1, 4, "0", "public", 0.5, False])
def test_malformed_chunk_level_fails_closed(level):
    chunk = RetrievedChunk(id="bad", text="sensitive", metadata={"access_level": level})
    assert chunk.access_level == AccessLevel.RESTRICTED
    assert not allowed(chunk.access_level, "employee")
    assert not allowed(level, "employee")


def test_keyword_index_accepts_documents_without_ascii_tokens(store):
    store.collection.upsert(
        ids=["unicode"],
        embeddings=HashEmbedder().embed(["你好 !!!"]),
        documents=["你好 !!!"],
        metadatas=[{"source": "unicode.md", "sha256": "h", "access_level": 0}],
    )
    assert store.keyword_search("hello", "guest", 5) == []


def test_extremely_long_citation_number_does_not_break_answer():
    chunk = RetrievedChunk(id="one", text="evidence", metadata={"source": "one.md"})
    citations = build_citations("Fact [1]. Invalid [" + "9" * 5000 + "].", [chunk])
    assert [c.number for c in citations] == [1]


@pytest.mark.parametrize(
    "setting,value",
    [
        ("EMBEDDING_BATCH_SIZE", 0),
        ("INGEST_WORKERS", 0),
        ("RETRIEVAL_K", 0),
        ("FINAL_K", 0),
        ("RRF_K", -1),
        ("RERANK_CANDIDATES", -1),
        ("RERANK_CHARS", 0),
        ("RATE_LIMIT_PER_MIN", -1),
    ],
)
def test_invalid_sizes_fail_before_running_pipeline(setting, value):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{setting: value})


def test_zero_rate_limit_and_rerank_candidates_are_supported():
    settings = Settings(_env_file=None, RATE_LIMIT_PER_MIN=0, RERANK_CANDIDATES=0, RRF_K=0)
    assert settings.rate_limit_per_min == settings.rerank_candidates == settings.rrf_k == 0


def test_loader_rejects_paths_outside_knowledge_base(settings, tmp_path, monkeypatch):
    from rag import loaders

    outside = tmp_path / "outside.md"
    outside.write_text("Never index this private file.", encoding="utf-8")

    def unexpected_read(path):
        pytest.fail("An out-of-root document must be rejected before reading")

    monkeypatch.setattr(loaders, "read_text", unexpected_read)
    assert loaders.load_document(outside, settings) is None


def test_loader_reads_the_checked_canonical_path(settings, kb, monkeypatch):
    """Simulate a public alias resolving to an internal restricted file without OS link privileges."""
    from pathlib import Path

    from rag import loaders

    alias = kb / "company" / "Public alias.md"
    restricted = kb / "employees" / "Alex Chen.md"
    original_resolve = Path.resolve

    def resolve(path, *args, **kwargs):
        return original_resolve(restricted if path == alias else path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", resolve)
    document = loaders.load_document(alias, settings)
    assert document.source == "employees/Alex Chen.md"
    assert document.title == "Alex Chen"
    assert document.access_level == AccessLevel.RESTRICTED
    assert "$115,000" in document.text


def test_internal_aliases_do_not_duplicate_chunks(settings, store, kb, monkeypatch):
    from pathlib import Path

    alias = kb / "company" / "Public alias.md"
    alias.write_text("Placeholder for simulated filesystem link.", encoding="utf-8")
    restricted = kb / "employees" / "Alex Chen.md"
    original_resolve = Path.resolve

    def resolve(path, *args, **kwargs):
        return original_resolve(restricted if path == alias else path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", resolve)
    stats = ingest(settings, store)
    assert stats["documents"] == stats["new"] == 4
    assert len(store.indexed_hashes()) == 4
    assert not any(c.access_level == AccessLevel.RESTRICTED for c in store.vector_search("salary", "guest", 10))
