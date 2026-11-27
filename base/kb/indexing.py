"""Build version-scoped Qdrant points and activate only validated revisions."""
from __future__ import annotations

import asyncio
import uuid
from collections import defaultdict
from collections.abc import Sequence

from qdrant_client import QdrantClient, models
from sqlalchemy import select
from sqlalchemy.orm import Session

from kb.config import settings
from kb.hybrid import (
    Embedder,
    collection_for_version,
    qdrant_client,
    search_filter,
    sparse_bm25,
    sparse_document_bm25,
    token_count,
)
from kb.models import (
    CorpusVersion,
    Document,
    Fragment,
    FragmentApplicability,
    Page,
    PageApplicability,
)
from kb.repository import activate_corpus_version

BATCH_SIZE = 48


def ensure_collection(client: QdrantClient | None = None, version_id: uuid.UUID | str | None = None) -> QdrantClient:
    client = client or qdrant_client()
    collection_name = collection_for_version(str(version_id)) if version_id is not None else settings.qdrant_collection
    names = {item.name for item in client.get_collections().collections}
    if collection_name not in names:
        client.create_collection(
            collection_name=collection_name,
            vectors_config={"dense": models.VectorParams(size=settings.embedding_dimensions, distance=models.Distance.COSINE)},
            sparse_vectors_config={
                "bm25": models.SparseVectorParams(
                    index=models.SparseIndexParams(on_disk=False),
                    modifier=models.Modifier.IDF,
                )
            },
        )
    for field in ("corpus_version_id", "applicable_models", "page_kind"):
        try:
            client.create_payload_index(
                collection_name=collection_name,
                field_name=field,
                field_schema="keyword",
            )
        except Exception:
            # An existing index is expected on repeated imports.
            pass
    return client


def _all_fragments(session: Session, version_id: uuid.UUID):
    rows = session.execute(
        select(Fragment, Page, Document)
        .join(Page, Fragment.page_id == Page.id)
        .join(Document, Page.document_id == Document.id)
        .where(Document.corpus_version_id == version_id)
        .order_by(Document.id, Page.pdf_page, Fragment.ordinal)
    ).all()
    page_models: dict[uuid.UUID, set[str]] = defaultdict(set)
    for page_id, engine in session.execute(select(PageApplicability.page_id, PageApplicability.engine_model)).all():
        page_models[page_id].add(engine)
    fragment_models: dict[uuid.UUID, set[str]] = defaultdict(set)
    for fragment_id, engine in session.execute(select(FragmentApplicability.fragment_id, FragmentApplicability.engine_model)).all():
        fragment_models[fragment_id].add(engine)
    return [
        (fragment, page, document, sorted(fragment_models[fragment.id] or page_models[page.id]))
        for fragment, page, document in rows
        if (fragment_models[fragment.id] or page_models[page.id]) and page.page_kind.casefold() not in {"toc", "table_of_contents", "contents"}
    ]


def index_corpus_version(
    session: Session,
    version_id: uuid.UUID,
    *,
    client: QdrantClient | None = None,
    embedder: Embedder | None = None,
) -> int:
    """Upsert all searchable fragments; raises on incomplete embedding/indexing."""
    version = session.get(CorpusVersion, version_id)
    if version is None:
        raise LookupError(f"Unknown corpus version: {version_id}")
    if version.is_active:
        raise ValueError("refusing to mutate the active corpus index; create a new revision first")
    rows = _all_fragments(session, version_id)
    if not rows:
        raise ValueError("corpus version contains no searchable fragments")
    client = ensure_collection(client, version_id)
    collection_name = collection_for_version(str(version_id))
    client.delete(
        collection_name=collection_name,
        points_selector=models.FilterSelector(
            filter=models.Filter(must=[
                models.FieldCondition(
                    key="corpus_version_id",
                    match=models.MatchValue(value=str(version_id)),
                )
            ])
        ),
        wait=True,
    )
    embedder = embedder or Embedder()
    total_tokens = sum(
        token_count(fragment.search_text.strip() or fragment.text)
        for fragment, _, _, _ in rows
    )
    average_length = total_tokens / len(rows)
    for start in range(0, len(rows), BATCH_SIZE):
        batch = rows[start : start + BATCH_SIZE]
        texts = [fragment.search_text.strip() or fragment.text for fragment, _, _, _ in batch]
        vectors = asyncio.run(embedder.embed_many(texts)) if settings.embedding_url else [None] * len(batch)
        if vectors and vectors[0] is not None and len(vectors[0]) != settings.embedding_dimensions:
            raise ValueError("embedding_dimension_mismatch")
        points = []
        for (fragment, page, document, applicable), text, vector in zip(batch, texts, vectors):
            payload = {
                "fragment_id": str(fragment.id),
                "page_id": str(page.id),
                "document_id": str(document.id),
                "manual": document.manual,
                "pdf_page": page.pdf_page,
                "corpus_version_id": str(version.id),
                "applicable_models": applicable,
                "page_kind": page.page_kind,
                "text": fragment.text,
                "search_text": text,
                "module_code": page.module_code,
            }
            vector_map = {"bm25": sparse_document_bm25(text, average_length)}
            if vector is not None:
                vector_map["dense"] = vector
            points.append(models.PointStruct(id=str(fragment.id), vector=vector_map, payload=payload))
        client.upsert(collection_name=collection_name, points=points, wait=True)
    count = client.count(
        collection_name=collection_name,
        count_filter=models.Filter(must=[models.FieldCondition(key="corpus_version_id", match=models.MatchValue(value=str(version_id)))]),
        exact=True,
    ).count
    if count < len(rows):
        raise RuntimeError(f"incomplete_qdrant_index: expected {len(rows)}, found {count}")
    return len(rows)


def activate_indexed_version(
    session: Session,
    version_id: uuid.UUID,
    *,
    control_queries: Sequence[tuple[str, str, uuid.UUID]] = (),
    client: QdrantClient | None = None,
) -> None:
    """Activate only after point-count and known-answer checks pass."""
    if not control_queries:
        raise ValueError("at least one known-answer control query is required before activation")
    version = session.get(CorpusVersion, version_id)
    if version is None:
        raise LookupError(f"Unknown corpus version: {version_id}")
    client = client or qdrant_client()
    collection_name = collection_for_version(str(version_id))
    ensure_collection(client, version_id)
    expected = len(_all_fragments(session, version_id))
    actual = client.count(
        collection_name=collection_name,
        count_filter=models.Filter(must=[models.FieldCondition(key="corpus_version_id", match=models.MatchValue(value=str(version_id)))]),
        exact=True,
    ).count
    if expected == 0 or actual < expected:
        raise RuntimeError("corpus_version_not_fully_indexed")
    for engine, query, expected_fragment_id in control_queries:
        results = client.query_points(
            collection_name=collection_name,
            query=sparse_bm25(query),
            using="bm25",
            query_filter=search_filter(engine, str(version_id)),
            limit=40,
            with_payload=True,
        ).points
        if not any(
            str(result.id) == str(expected_fragment_id) and float(result.score) > 0.0
            for result in results
        ):
            raise RuntimeError(f"control_search_failed: {engine} {query}")
    activate_corpus_version(session, version_id)
