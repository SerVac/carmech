"""Qdrant hybrid retrieval and BGE-M3 HTTP embeddings."""
from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from typing import Any

import httpx
from qdrant_client import QdrantClient, models

from kb.config import settings

TOKEN_RE = re.compile(r"[\w]+", re.UNICODE)


def token_count(text: str) -> int:
    return len(TOKEN_RE.findall(text.casefold()))


def _term_id(token: str) -> int:
    # Stable positive 31-bit ids let Qdrant store a deterministic sparse channel.
    return int.from_bytes(hashlib.blake2s(token.casefold().encode(), digest_size=4).digest(), "big") & 0x7FFFFFFF


def _token_counts(text: str) -> dict[int, int]:
    counts = Counter(TOKEN_RE.findall(text.casefold()))
    hashed: dict[int, int] = {}
    for token, tf in counts.items():
        index = _term_id(token)
        hashed[index] = hashed.get(index, 0) + tf
    return hashed


def sparse_bm25(text: str) -> models.SparseVector:
    """Encode query terms; Qdrant's IDF modifier supplies corpus inverse frequency."""
    pairs = sorted((index, 1.0) for index in _token_counts(text))
    return models.SparseVector(indices=[i for i, _ in pairs], values=[v for _, v in pairs])


def sparse_document_bm25(text: str, average_length: float, *, k1: float = 1.2, b: float = 0.75) -> models.SparseVector:
    """Encode BM25 term-frequency saturation and length normalization per fragment."""
    counts = _token_counts(text)
    doc_length = max(1, sum(counts.values()))
    avg = max(1.0, average_length)
    norm = k1 * (1.0 - b + b * doc_length / avg)
    pairs = sorted(
        (index, (tf * (k1 + 1.0)) / (tf + norm))
        for index, tf in counts.items()
    )
    return models.SparseVector(indices=[i for i, _ in pairs], values=[v for _, v in pairs])


class Embedder:
    def __init__(self, url: str | None = None, api_key: str | None = None, model: str | None = None):
        self.url = url or settings.embedding_url
        self.api_key = api_key or settings.embedding_api_key
        self.model = model or settings.embedding_model

    async def embed(self, text: str) -> list[float]:
        return (await self.embed_many([text]))[0]

    async def embed_many(self, texts: list[str]) -> list[list[float]]:
        if not self.url:
            raise RuntimeError("embedding_unconfigured")
        url = self.url.rstrip("/")
        if not url.endswith(("/embeddings", "/embed", "/embed/") ):
            url += "/embeddings"
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        body: dict[str, Any] = {"input": texts if url.endswith("/embeddings") else texts}
        if self.model:
            body["model"] = self.model
        async with httpx.AsyncClient(timeout=settings.embedding_timeout_seconds) as client:
            response = await client.post(url, json=body, headers=headers)
            response.raise_for_status()
            data = response.json()
        # OpenAI-compatible and common TEI/BGE-M3 wrappers.
        vectors = [entry.get("embedding") for entry in data["data"]] if isinstance(data.get("data"), list) else None
        if vectors is None:
            vectors = data.get("embeddings")
        if vectors is None:
            vectors = data.get("dense_vecs")
        if vectors is None and isinstance(data.get("embedding"), list):
            vectors = data["embedding"]
        if isinstance(vectors, list) and vectors and isinstance(vectors[0], (int, float)):
            vectors = [vectors]
        if not isinstance(vectors, list) or len(vectors) != len(texts) or any(not isinstance(v, list) or not v or not all(isinstance(x, (int, float)) for x in v) for v in vectors):
            raise RuntimeError("invalid_embedding_response")
        return [[float(x) for x in vector] for vector in vectors]


def qdrant_client() -> QdrantClient:
    return QdrantClient(url=settings.qdrant_url, timeout=8)


def collection_for_version(version_id: str) -> str:
    """Keep each corpus revision physically isolated for safe staging/activation."""
    suffix = re.sub(r"[^a-zA-Z0-9]", "", str(version_id))
    return f"{settings.qdrant_collection}_{suffix}"


def search_filter(engine: str, version_id: str) -> models.Filter:
    """Shared engine/revision/body filter used by retrieval and activation probes."""
    return models.Filter(
        must=[
            models.FieldCondition(key="corpus_version_id", match=models.MatchValue(value=version_id)),
            models.FieldCondition(key="applicable_models", match=models.MatchValue(value=engine)),
        ],
        must_not=[
            models.FieldCondition(
                key="page_kind",
                match=models.MatchAny(any=["toc", "table_of_contents", "contents"]),
            )
        ],
    )


def retrieve(client: QdrantClient, query: str, engine: str, version_id: str, vector: list[float] | None, limit: int = 40):
    """Return candidate points under the same engine/version filter for both channels."""
    flt = search_filter(engine, version_id)
    client = client or qdrant_client()
    collection = collection_for_version(version_id)
    sparse = sparse_bm25(query)
    sparse_points = client.query_points(
        collection_name=collection,
        query=sparse,
        using="bm25",
        query_filter=flt,
        limit=limit,
        with_payload=True,
    ).points
    dense_points = []
    if vector is not None:
        dense_points = client.query_points(
            collection_name=collection,
            query=vector,
            using="dense",
            query_filter=flt,
            limit=limit,
            with_payload=True,
        ).points
    # Reciprocal rank fusion over point ids. Sparse-only degradation remains useful.
    scores: dict[str, float] = {}
    points: dict[str, Any] = {}
    for result in (dense_points, sparse_points):
        for rank, point in enumerate(result, 1):
            # Qdrant can return zero-score candidates for an out-of-vocabulary
            # query under a filter. Those are a true lexical/vector miss.
            if float(getattr(point, "score", 0.0)) <= 0.0:
                continue
            key = str(point.id)
            points[key] = point
            scores[key] = scores.get(key, 0.0) + 1.0 / (60 + rank)
    return [(points[key], score) for key, score in sorted(scores.items(), key=lambda item: item[1], reverse=True)]
