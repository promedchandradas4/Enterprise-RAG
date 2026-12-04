from rag.access import AccessLevel, clearance_for
from rag.answer import build_citations
from rag.chunking import semantic_chunks
from rag.ingest import ingest
from rag.loaders import load_documents
from rag.models import Document, RetrievedChunk
from rag.retriever import Retriever
from rag.store import reciprocal_rank_fusion


def test_access_levels_from_folders(settings):
    docs = {d.source: d for d in load_documents(settings)}
    assert docs["company/about.md"].access_level == AccessLevel.PUBLIC
    assert docs["contracts/Contract with Roadway.md"].access_level == AccessLevel.CONFIDENTIAL
    assert docs["employees/Alex Chen.md"].access_level == AccessLevel.RESTRICTED


def test_unknown_role_fails_closed():
    assert clearance_for("hacker") == AccessLevel.PUBLIC
    assert clearance_for("admin") == AccessLevel.RESTRICTED


def test_semantic_chunks_keep_title_and_overlap():
    text = "# Title\n\n## Part\n\n" + " ".join(f"sentence number {i}." for i in range(200))
    doc = Document(source="a.md", doc_type="x", title="Title", text=text, sha256="h", access_level=0)
    chunks = semantic_chunks(doc, size=300, overlap=60)
    assert len(chunks) > 3
    assert all(c.text.startswith("[Title > Part]") for c in chunks)
    assert all(len(c.text) <= 300 + 40 for c in chunks)
    assert len({c.id for c in chunks}) == len(chunks)


def test_incremental_ingest(settings, store, kb):
    first = ingest(settings, store)
    assert first["new"] == 4 and first["chunks_added"] > 0

    again = ingest(settings, store)
    assert again["new"] == 0 and again["changed"] == 0 and again["chunks_added"] == 0

    (kb / "products" / "Carllm.md").write_text("# Carllm\n\nCarllm now covers motorbikes too.", encoding="utf-8")
    (kb / "company" / "about.md").unlink()
    third = ingest(settings, store)
    assert third["changed"] == 1 and third["removed"] == 1
    assert "company/about.md" not in store.indexed_hashes()


def test_rbac_filters_vector_and_keyword_search(settings, store):
    ingest(settings, store)
    retriever = Retriever(store, settings)

    guest, _ = retriever.retrieve("Alex Chen salary", role="guest")
    assert all(c.access_level == 0 for c in guest)
    assert not any("115,000" in c.text for c in guest)

    hr, _ = retriever.retrieve("Alex Chen salary", role="hr")
    assert any("115,000" in c.text for c in hr)

    manager, _ = retriever.retrieve("Roadway contract price", role="manager")
    assert any("50,000" in c.text for c in manager)
    assert not any(c.access_level == AccessLevel.RESTRICTED for c in manager)


def test_rrf_fusion_rewards_agreement():
    a = RetrievedChunk(id="a", text="", metadata={})
    b = RetrievedChunk(id="b", text="", metadata={})
    c = RetrievedChunk(id="c", text="", metadata={})
    fused = reciprocal_rank_fusion([[a, b, c], [b, c]])
    # b and c appear in both lists, so they beat a, which is only first in one list
    assert [x.id for x in fused] == ["b", "c", "a"]


def test_citations_only_reference_real_sources():
    chunks = [RetrievedChunk(id=str(i), text=f"t{i}", metadata={"source": f"s{i}.md"}) for i in range(3)]
    cites = build_citations("Founded in 2015 [1][3]. Also [9].", chunks)
    assert [c.number for c in cites] == [1, 3]
    assert cites[1].source == "s2.md"
