"""HTTP client for the reranker: local cross-encoder, or 302.AI (Voyage) when a model is set."""
from __future__ import annotations

import math

import httpx

from kb.config import settings

Candidate = tuple[object, float]


async def rerank_candidates(query: str, candidates: list[Candidate]) -> list[Candidate]:
    """Reorder a bounded candidate union, raising when the service is unavailable."""
    if not settings.reranker_url or not candidates:
        return candidates
    if len(candidates) > settings.reranker_max_candidates:
        raise ValueError("reranker_candidate_limit_exceeded")

    texts = []
    for point, _ in candidates:
        payload = getattr(point, "payload", None) or {}
        texts.append(str(payload.get("text") or payload.get("search_text") or "")[:12000])

    headers = {}
    if settings.reranker_api_key:
        headers["Authorization"] = f"Bearer {settings.reranker_api_key}"
    if settings.reranker_model:
        body = {"model": settings.reranker_model, "query": query, "documents": texts}
    else:
        body = {"query": query, "candidates": [
            {"id": str(point.id), "text": text} for (point, _), text in zip(candidates, texts)
        ]}
    async with httpx.AsyncClient(
        timeout=settings.reranker_timeout_seconds,
        trust_env=False,
    ) as client:
        response = await client.post(
            settings.reranker_url.rstrip("/") + "/rerank",
            json=body,
            headers=headers,
        )
        response.raise_for_status()
        result = response.json()

    if settings.reranker_model:
        return _voyage_order(result, candidates)

    rows = result.get("scores")
    if not isinstance(rows, list) or len(rows) != len(candidates):
        raise RuntimeError("invalid_reranker_response")
    score_by_id: dict[str, float] = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            raise RuntimeError("invalid_reranker_response")
        score = row.get("score")
        if (
            isinstance(score, bool)
            or not isinstance(score, (int, float))
            or not math.isfinite(score)
        ):
            raise RuntimeError("invalid_reranker_response")
        score_by_id[row["id"]] = float(score)

    if len(score_by_id) != len(candidates):
        raise RuntimeError("duplicate_reranker_response_ids")
    ordered = []
    for point, _ in candidates:
        point_id = str(point.id)
        if point_id not in score_by_id:
            raise RuntimeError("incomplete_reranker_response")
        ordered.append((point, score_by_id[point_id]))
    return sorted(ordered, key=lambda item: item[1], reverse=True)


def _voyage_order(result: dict, candidates: list[Candidate]) -> list[Candidate]:
    """302.AI answers with input indexes, not our ids; map them back by position."""
    rows = result.get("results")
    if not isinstance(rows, list):
        rows = result.get("data")
    if not isinstance(rows, list) or len(rows) != len(candidates):
        raise RuntimeError("invalid_reranker_response")
    scores: dict[int, float] = {}
    for row in rows:
        index = row.get("index") if isinstance(row, dict) else None
        score = row.get("relevance_score") if isinstance(row, dict) else None
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(candidates) or index in scores:
            raise RuntimeError("invalid_reranker_response")
        if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score):
            raise RuntimeError("invalid_reranker_response")
        scores[index] = float(score)
    ordered = [(point, scores[i]) for i, (point, _) in enumerate(candidates)]
    return sorted(ordered, key=lambda item: item[1], reverse=True)