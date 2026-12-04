"""Offline test fixtures: a tiny knowledge base and the hash embedder, so tests need no API key."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rag.config import Settings  # noqa: E402
from rag.llm import HashEmbedder  # noqa: E402
from rag.store import KnowledgeStore  # noqa: E402

DOCS = {
    "company/about.md": "# About Acme\n\nAcme was founded by Avery Lancaster in 2015 in San Francisco.\n\n## Growth\n\nAcme grew to 200 employees by 2020.",
    "products/Carllm.md": "# Carllm\n\nCarllm is an auto insurance portal with AI-powered pricing for drivers.",
    "contracts/Contract with Roadway.md": "# Contract with Roadway Insurance\n\nRoadway pays $50,000 per year for Carllm. The term is 24 months.",
    "employees/Alex Chen.md": "# Alex Chen\n\n- Job Title: Backend Engineer\n- Current Salary: $115,000\n- Date of Birth: March 15, 1990",
}


@pytest.fixture
def kb(tmp_path: Path) -> Path:
    root = tmp_path / "kb"
    for rel, text in DOCS.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


@pytest.fixture
def settings(kb: Path, tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,  # tests must not depend on the developer's local .env
        KB_PATH=kb,
        VECTOR_DB_PATH=tmp_path / "chroma",
        EMBEDDING_PROVIDER="hash",
        ENABLE_QUERY_REWRITE=False,
        ENABLE_RERANK=False,
        CHUNK_SIZE=300,
        CHUNK_OVERLAP=50,
        COLLECTION_NAME="test",
    )


@pytest.fixture
def store(settings: Settings) -> KnowledgeStore:
    return KnowledgeStore(settings, HashEmbedder())
