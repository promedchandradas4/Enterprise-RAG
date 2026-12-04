"""Central configuration. Every value can be overridden in .env or the environment."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=PROJECT_ROOT / ".env", extra="ignore")

    @model_validator(mode="after")
    def replace_deprecated_fast_model(self):
        if self.fast_model == "gpt-4.1-nano":
            self.fast_model = self.llm_model
        return self

    # --- LLM provider (any OpenAI-compatible endpoint: OpenAI, Groq, Ollama, OpenRouter...) ---
    openai_api_key: str = Field(default="", alias="OPENAI_API_KEY")
    llm_base_url: str | None = Field(default=None, alias="LLM_BASE_URL")
    llm_model: str = Field(default="gpt-4.1-mini", alias="LLM_MODEL")
    # A cheaper model for query rewriting, reranking and LLM chunking
    fast_model: str = Field(default="gpt-4.1-nano", alias="FAST_MODEL")

    # --- Embeddings ---
    embedding_provider: str = Field(default="openai", alias="EMBEDDING_PROVIDER")  # openai | hash
    embedding_model: str = Field(default="text-embedding-3-large", alias="EMBEDDING_MODEL")
    embedding_base_url: str | None = Field(default=None, alias="EMBEDDING_BASE_URL")
    embedding_batch_size: int = Field(default=64, gt=0, alias="EMBEDDING_BATCH_SIZE")

    # --- Storage ---
    knowledge_base_path: Path = Field(default=PROJECT_ROOT / "data" / "knowledge-base", alias="KB_PATH")
    vector_db_path: Path = Field(default=PROJECT_ROOT / "storage" / "chroma", alias="VECTOR_DB_PATH")
    collection_name: str = Field(default="enterprise_kb", alias="COLLECTION_NAME")

    # --- Chunking ---
    chunking_mode: str = Field(default="semantic", alias="CHUNKING_MODE")  # semantic | llm
    chunk_size: int = Field(default=1200, gt=0, alias="CHUNK_SIZE")  # characters
    chunk_overlap: int = Field(default=250, ge=0, alias="CHUNK_OVERLAP")
    ingest_workers: int = Field(default=3, gt=0, alias="INGEST_WORKERS")

    # --- Retrieval ---
    retrieval_k: int = Field(default=20, gt=0, alias="RETRIEVAL_K")
    final_k: int = Field(default=8, gt=0, alias="FINAL_K")
    enable_query_rewrite: bool = Field(default=True, alias="ENABLE_QUERY_REWRITE")
    enable_rerank: bool = Field(default=True, alias="ENABLE_RERANK")
    enable_hybrid: bool = Field(default=True, alias="ENABLE_HYBRID")
    rrf_k: int = Field(default=60, ge=0, alias="RRF_K")
    # Rerank only the top candidates, each truncated: ~10k characters per question instead of ~30k
    rerank_candidates: int = Field(default=12, ge=0, alias="RERANK_CANDIDATES")
    rerank_chars: int = Field(default=800, gt=0, alias="RERANK_CHARS")

    # --- Access control ---
    # Folder name (first level under the knowledge base) -> access level
    folder_access: dict[str, str] = Field(
        default={
            "company": "public",
            "products": "public",
            "contracts": "confidential",
            "employees": "restricted",
        },
        alias="FOLDER_ACCESS",
    )
    # Unmapped folders fail CLOSED: a new "payroll/" folder must not become visible to employees
    default_access: str = Field(default="restricted", alias="DEFAULT_ACCESS")

    # --- API ---
    # JSON map of API key -> role, e.g. {"key-abc": "admin", "key-xyz": "employee"}
    api_keys: dict[str, str] = Field(default={}, alias="API_KEYS")
    # Dev mode (trust `role` from the request body) must be switched on explicitly.
    dev_mode: bool = Field(default=False, alias="DEV_MODE")
    # Gradio UI logins: {"alice": {"password": "...", "role": "hr"}}. Empty + DEV_MODE = role dropdown.
    ui_users: dict[str, dict[str, str]] = Field(default={}, alias="UI_USERS")
    auth_users_file: Path = Field(default=PROJECT_ROOT / "storage" / "auth_users.json", alias="AUTH_USERS_FILE")
    jwt_secret: str = Field(default="", alias="JWT_SECRET")
    jwt_minutes: int = Field(default=15, gt=0, alias="JWT_MINUTES")
    jwt_secure_cookie: bool = Field(default=False, alias="JWT_SECURE_COOKIE")
    # Requests per minute per API key (or per client IP in dev mode). 0 disables the limit.
    rate_limit_per_min: int = Field(default=30, ge=0, alias="RATE_LIMIT_PER_MIN")
    company_name: str = Field(default="Insurellm", alias="COMPANY_NAME")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")


@lru_cache
def get_settings() -> Settings:
    return Settings()
