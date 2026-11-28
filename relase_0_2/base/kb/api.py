"""FastAPI endpoints for page retrieval and evidence verification."""
from __future__ import annotations

import logging
import re
import time
import uuid
from typing import Any

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from qdrant_client import QdrantClient, models as qdrant_models
from sqlalchemy import select
from sqlalchemy.orm import Session

from kb import models
from kb.config import settings
from kb.db import get_session
from kb.hybrid import Embedder, collection_for_version, qdrant_client, retrieve
from kb.rerank import rerank_candidates

app = FastAPI(title="Knowledge Base API", version="1.0.0")
logger = logging.getLogger("uvicorn.error")
logger.setLevel(logging.INFO)

ENGINE_MODELS = {
    "ЯМЗ-236М2", "ЯМЗ-536", "ЗМЗ-5234.10", "ЗМЗ-40905.10", "ЗМЗ-40904.10"
}


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    engine_model: str
    text: str = Field(min_length=1, max_length=4000)
    limit: int = Field(default=4, ge=1, le=4)


class QuoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    engine_model: str
    evidence_id: str
    text: str = Field(min_length=1, max_length=1000)
    manual: str | None = None
    pdf_page: int | None = Field(default=None, ge=1)
    fragment_id: str | None = None
    node: str | None = None
    row_label: str | None = None
    column_header: str | None = None
    modification: str | None = None


def _normalize(value: str) -> str:
    return re.sub(r"\s+", " ", value.casefold().replace("ё", "е")).strip()


def _active_version(db: Session):
    return db.scalar(select(models.CorpusVersion).where(models.CorpusVersion.is_active.is_(True)))


def _page_allowed(db: Session, page_id: uuid.UUID, engine: str) -> bool:
    return db.scalar(select(models.PageApplicability.page_id).where(
        models.PageApplicability.page_id == page_id,
        models.PageApplicability.engine_model == engine,
    )) is not None


def _quote_support(
    db: Session,
    evidence_id: str,
    engine: str,
    quote: str,
    manual: str | None,
    pdf_page: int | None,
):
    try:
        page_id = uuid.UUID(evidence_id)
    except ValueError:
        return None
    page = db.get(models.Page, page_id)
    active = _active_version(db)
    if (
        page is None
        or active is None
        or page.page_kind.casefold() in {"toc", "table_of_contents", "contents"}
        or not _page_allowed(db, page_id, engine)
    ):
        return None
    doc = db.get(models.Document, page.document_id)
    if (
        doc is None
        or doc.corpus_version_id != active.id
        or (manual is not None and doc.manual != manual)
        or (pdf_page is not None and page.pdf_page != pdf_page)
    ):
        return None
    normalized_quote = _normalize(quote)
    source = _normalize(page.raw_text or "") or _normalize(page.search_text or "")
    if not normalized_quote or normalized_quote not in source:
        return None
    return page, doc


def _contains_exact_value_and_unit(quote: str, value: str, unit: str | None) -> bool:
    """Require the complete recorded value and unit as separate whole tokens."""
    normalized_quote = _normalize(quote)
    normalized_value = _normalize(str(value))
    if not normalized_value:
        return False
    if unit:
        normalized_unit = _normalize(unit)
        pair_pattern = rf"(?<!\w){re.escape(normalized_value)}\s+{re.escape(normalized_unit)}(?!\w)"
        return re.search(pair_pattern, normalized_quote) is not None
    value_pattern = rf"(?<!\w){re.escape(normalized_value)}(?!\w)"
    return re.search(value_pattern, normalized_quote) is not None


def _record_context_present(fragment_text: str, fields: tuple[str, ...]) -> bool:
    source = _normalize(fragment_text)
    return all(_normalize(field) in source for field in fields if field)


def _verified_record_values(records: list[Any], context: tuple[str, ...]) -> set[tuple[str, str | None]]:
    """Select verified values by structured row/column/modification labels."""
    normalized_context = tuple(_normalize(field) for field in context)
    return {
        (record.value_text, record.unit)
        for record in records
        if record.is_verified
        and tuple(_normalize(field or "") for field in (
            record.node,
            record.row_label,
            record.column_header,
            record.modification,
        )) == normalized_context
    }


@app.get("/health")
def health(db: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        version = _active_version(db)
        if version is None:
            raise HTTPException(status_code=503, detail={"error": "active_corpus_unavailable"})
        client = qdrant_client()
        collection = collection_for_version(str(version.id))
        client.get_collection(collection)
        active_points = client.count(
            collection_name=collection,
            count_filter=qdrant_models.Filter(must=[
                qdrant_models.FieldCondition(
                    key="corpus_version_id",
                    match=qdrant_models.MatchValue(value=str(version.id)),
                )
            ]),
            exact=True,
        ).count
        if not active_points:
            raise HTTPException(status_code=503, detail={"error": "active_corpus_not_indexed"})
        return {
            "ok": True,
            "database": "ready",
            "qdrant": "ready",
            "corpus_version": str(version.id),
            "indexed_points": active_points,
            "embedding": "configured" if settings.embedding_url else "bm25_only",
            "reranker": "configured" if settings.reranker_url else "disabled",
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail={"error": "dependency_unavailable", "dependency": "qdrant_or_database"}) from exc


@app.post("/search")
async def search(request: SearchRequest, db: Session = Depends(get_session)) -> dict[str, Any]:
    started_at = time.perf_counter()
    if request.engine_model not in ENGINE_MODELS:
        raise HTTPException(status_code=422, detail={"error": "unknown_engine_model"})
    try:
        version = _active_version(db)
    except Exception as exc:
        raise HTTPException(status_code=503, detail={"error": "database_unavailable"}) from exc
    if version is None:
        raise HTTPException(status_code=503, detail={"error": "active_corpus_unavailable"})
    dense = None
    if settings.embedding_url:
        try:
            dense = await Embedder().embed(request.text)
        except Exception as exc:
            # Dense service failures degrade to the sparse BM25 channel.
            logger.warning(
                "embedding_fallback engine=%s error=%s",
                request.engine_model,
                type(exc).__name__,
            )
            dense = None
    try:
        candidates = retrieve(qdrant_client(), request.text, request.engine_model, str(version.id), dense)
    except Exception as exc:
        raise HTTPException(status_code=503, detail={"error": "search_backend_unavailable"}) from exc

    retrieval = "hybrid" if dense is not None else "bm25"
    rerank_ms = 0.0
    if dense is not None and settings.reranker_url and candidates:
        rerank_started_at = time.perf_counter()
        try:
            candidates = await rerank_candidates(request.text, candidates)
            retrieval = "hybrid_reranked"
        except Exception as exc:
            logger.warning(
                "reranker_fallback engine=%s error=%s",
                request.engine_model,
                type(exc).__name__,
            )
        finally:
            rerank_ms = (time.perf_counter() - rerank_started_at) * 1000

    page_scores: dict[str, float] = {}
    matched_fragments: dict[str, list[tuple[float, str, str]]] = {}
    for point, score in candidates:
        payload = point.payload or {}
        pid = payload.get("page_id")
        fid = payload.get("fragment_id", str(point.id))
        chunk_text = payload.get("text") or payload.get("search_text") or ""
        if not pid:
            continue
        page_scores[pid] = max(page_scores.get(pid, 0), score)
        matched_fragments.setdefault(pid, []).append((score, str(fid), str(chunk_text)))
    ordered = sorted(page_scores, key=page_scores.get, reverse=True)
    result_pages = []
    try:
        for raw_id in ordered:
            try:
                pid = uuid.UUID(raw_id)
            except ValueError:
                continue
            page = db.get(models.Page, pid)
            if page is None or page.page_kind == "toc" or not _page_allowed(db, pid, request.engine_model):
                continue
            doc = db.get(models.Document, page.document_id)
            if doc is None or doc.corpus_version_id != version.id:
                continue
            evidence = sorted(matched_fragments[raw_id], reverse=True)[:3]
            result_pages.append({
                "evidence_id": str(page.id),
                "manual": doc.manual,
                "pdf_page": page.pdf_page,
                "score": page_scores[raw_id],
                "excerpt": page.search_text,
                "matched_fragments": [{"fragment_id": fid, "text": txt[:1600]} for _, fid, txt in evidence],
                "has_continuation": bool(page.has_continuation),
            })
            if len(result_pages) >= request.limit:
                break
    except Exception as exc:
        raise HTTPException(status_code=503, detail={"error": "database_unavailable"}) from exc
    selected_ids = {item["evidence_id"] for item in result_pages}
    # A continuation is admitted only when the importer recorded an explicit
    # same-module link, and is returned with its own source identity.
    try:
        for item in list(result_pages):
            if not item["has_continuation"]:
                continue
            source_page = db.get(models.Page, uuid.UUID(item["evidence_id"]))
            next_id = source_page.continuation_page_id if source_page else None
            if next_id is None or str(next_id) in selected_ids:
                continue
            next_page = db.get(models.Page, next_id)
            next_doc = db.get(models.Document, next_page.document_id) if next_page else None
            if next_page is None or next_doc is None or next_doc.corpus_version_id != version.id:
                continue
            if not _page_allowed(db, next_page.id, request.engine_model):
                continue
            result_pages.append({
                "evidence_id": str(next_page.id),
                "manual": next_doc.manual,
                "pdf_page": next_page.pdf_page,
                "score": 0.0,
                "excerpt": next_page.search_text,
                "matched_fragments": [],
                "has_continuation": bool(next_page.has_continuation),
                "continuation_of": item["evidence_id"],
            })
            selected_ids.add(str(next_page.id))
    except Exception as exc:
        raise HTTPException(status_code=503, detail={"error": "database_unavailable"}) from exc
    elapsed_ms = (time.perf_counter() - started_at) * 1000
    logger.info(
        "search_complete engine=%s retrieval=%s candidates=%d pages=%d rerank_ms=%.1f total_ms=%.1f",
        request.engine_model,
        retrieval,
        len(candidates),
        len(result_pages),
        rerank_ms,
        elapsed_ms,
    )
    return {
        "corpus_version": str(version.id),
        "engine_model": request.engine_model,
        "pages": result_pages,
        "no_hit": not bool(result_pages),
        "retrieval": "hybrid" if dense is not None else "bm25",
        "reranked": retrieval == "hybrid_reranked",
        "reranker": (settings.reranker_model or "bge-reranker-v2-m3") if retrieval == "hybrid_reranked" else None,
    }


@app.post("/quote")
def quote(request: QuoteRequest, db: Session = Depends(get_session)) -> dict[str, Any]:
    if request.engine_model not in ENGINE_MODELS:
        raise HTTPException(status_code=422, detail={"error": "unknown_engine_model"})
    try:
        if _active_version(db) is None:
            raise HTTPException(status_code=503, detail={"error": "active_corpus_unavailable"})
        supported = _quote_support(
            db,
            request.evidence_id,
            request.engine_model,
            request.text,
            request.manual,
            request.pdf_page,
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail={"error": "database_unavailable"}) from exc
    normative_fields = (request.node, request.row_label, request.column_header, request.modification)
    has_normative_claim = any(value is not None for value in normative_fields) or bool(re.search(r"\d", request.text))
    if supported is None:
        return {
            "status": "unsupported", "supported": False, "reason": "quote_or_source_not_verified",
            "quote_supported": False, "normative_confirmed": False if has_normative_claim else None,
        }
    page, doc = supported
    result: dict[str, Any] = {
        "status": "supported",
        "supported": True,
        "evidence_id": str(page.id),
        "manual": doc.manual,
        "pdf_page": page.pdf_page,
        "quote_supported": True,
        "normative_confirmed": None,
    }
    if has_normative_claim:
        result["normative_confirmed"] = False
        if not all(value is not None and value.strip() for value in normative_fields) or not request.fragment_id:
            return {
                "status": "normative_unconfirmed",
                "supported": False,
                "reason": "numeric_or_table_claim_requires_fragment_and_complete_context",
                "evidence_id": str(page.id),
                "quote_supported": True,
                "normative_confirmed": False,
            }
        try:
            fragment_uuid = uuid.UUID(request.fragment_id)
        except ValueError:
            fragment_uuid = None
        fragment = db.get(models.Fragment, fragment_uuid) if fragment_uuid else None
        if fragment is None or fragment.page_id != page.id or _normalize(request.text) not in _normalize(fragment.text):
            return {
                "status": "normative_unconfirmed",
                "supported": False,
                "reason": "quote_not_verified_in_cited_fragment",
                "evidence_id": str(page.id),
                "quote_supported": True,
                "normative_confirmed": False,
            }
        stmt = select(models.VerifiedTableRecord).where(
            models.VerifiedTableRecord.page_id == page.id,
            models.VerifiedTableRecord.fragment_id == fragment.id,
            models.VerifiedTableRecord.engine_model == request.engine_model,
            models.VerifiedTableRecord.is_verified.is_(True),
        )
        records = db.scalars(stmt).all()
        unique = _verified_record_values(records, tuple(value for value in normative_fields if value))
        if len(unique) != 1:
            return {
                "status": "normative_unconfirmed",
                "supported": False,
                "reason": "missing_or_ambiguous_verified_record",
                "evidence_id": str(page.id),
                "quote_supported": True,
                "normative_confirmed": False,
            }
        value, unit = next(iter(unique))
        if not _contains_exact_value_and_unit(request.text, str(value), unit):
            return {
                "status": "normative_unconfirmed",
                "supported": False,
                "reason": "quoted_value_does_not_match_verified_record",
                "evidence_id": str(page.id),
                "quote_supported": True,
                "normative_confirmed": False,
            }
        result["normative"] = {"value": value, "unit": unit}
        result["normative_confirmed"] = True
    return result
