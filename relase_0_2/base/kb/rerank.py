"""HTTP client for the persistent local cross-encoder reranker."""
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

    request_candidates = []
    for point, _ in candidates:
        payload = getattr(point, "payload", None) or {}
        text = payload.get("text") or payload.get("search_text") or ""
        request_candidates.append({"id": str(point.id), "text": str(text)[:12000]})

    headers = {}
    if settings.reranker_api_key:
        headers["Authorization"] = f"Bearer {settings.reranker_api_key}"
    async with httpx.AsyncClient(
        timeout=settings.reranker_timeout_seconds,
        trust_env=False,
    ) as client:
        response = await client.post(
            settings.reranker_url.rstrip("/") + "/rerank",
            json={"query": query, "candidates": request_candidates},
            headers=headers,
        )
        response.raise_for_status()
        result = response.json()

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
