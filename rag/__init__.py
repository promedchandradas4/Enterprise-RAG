"""Enterprise RAG: a knowledge-base question answering engine.

Pipeline: load -> chunk -> embed -> store (Chroma + BM25) -> retrieve (hybrid + rewrite + rerank)
-> answer with citations, with role-based access control applied at retrieval time.
"""

__version__ = "1.1.0"
