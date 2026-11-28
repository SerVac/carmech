from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql+psycopg://kb:change-me@localhost:5432/knowledge_base"
    qdrant_url: str = "http://localhost:6333"
    qdrant_collection: str = "manual_chunks"
    embedding_url: str = "http://localhost:8001/v1/embeddings"
    embedding_api_key: str | None = None
    embedding_model: str = "BAAI/bge-m3"
    embedding_dimensions: int = Field(default=1024, gt=0)
    embedding_timeout_seconds: float = Field(default=30, gt=0)
    reranker_url: str | None = None
    reranker_api_key: str | None = None
    reranker_model: str | None = None
    reranker_timeout_seconds: float = Field(default=5, gt=0)
    reranker_max_candidates: int = Field(default=80, ge=1, le=80)
    pdf_root: str = "./pdfs"
    app_host: str = "0.0.0.0"
    app_port: int = Field(default=8000, gt=0, le=65535)


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
