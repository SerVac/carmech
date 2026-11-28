"""Reranker over 302.AI: request shape and order mapping, plus an opt-in live call."""
import asyncio
import json
import os
from types import SimpleNamespace

import httpx
import pytest

from kb import rerank
from kb.config import settings


def _cands(*texts):
    return [(SimpleNamespace(id=f"p{i}", payload={"text": t}), 0.0) for i, t in enumerate(texts)]


def _configure(monkeypatch, api_key="dummy", timeout=5):
    monkeypatch.setattr(settings, "reranker_url", "https://api.302.ai/v1")
    monkeypatch.setattr(settings, "reranker_model", "Qwen/Qwen3-Reranker-0.6B")
    monkeypatch.setattr(settings, "reranker_api_key", api_key)
    monkeypatch.setattr(settings, "reranker_timeout_seconds", timeout)


def _serve(monkeypatch, payload, sent):
    def handler(request):
        sent.append(request)
        return httpx.Response(200, json=payload)

    real = httpx.AsyncClient
    monkeypatch.setattr(
        rerank.httpx, "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), timeout=kw["timeout"]),
    )


def test_302ai_request_and_order(monkeypatch):
    _configure(monkeypatch)
    sent = []
    _serve(monkeypatch, {"results": [
        {"index": 1, "relevance_score": 0.9},
        {"index": 0, "relevance_score": 0.2},
    ]}, sent)
    out = asyncio.run(rerank.rerank_candidates("зазор клапанов", _cands("a", "b")))
    assert str(sent[0].url) == "https://api.302.ai/v1/rerank"
    assert sent[0].headers["authorization"] == "Bearer dummy"
    assert json.loads(sent[0].content) == {
        "model": "Qwen/Qwen3-Reranker-0.6B", "query": "зазор клапанов", "documents": ["a", "b"],
    }
    assert [p.id for p, _ in out] == ["p1", "p0"]


def test_302ai_rejects_incomplete_response(monkeypatch):
    _configure(monkeypatch)
    _serve(monkeypatch, {"results": [{"index": 0, "relevance_score": 0.5}]}, [])
    with pytest.raises(RuntimeError, match="invalid_reranker_response"):
        asyncio.run(rerank.rerank_candidates("q", _cands("a", "b")))


@pytest.mark.skipif(not os.environ.get("RERANK_302_KEY"), reason="set RERANK_302_KEY to call 302.AI")
def test_live_302_rerank(monkeypatch):
    _configure(monkeypatch, api_key=os.environ["RERANK_302_KEY"], timeout=20)
    out = asyncio.run(rerank.rerank_candidates(
        "регулировка тепловых зазоров клапанов",
        _cands("Рецепт борща со сметаной.", "Регулировка тепловых зазоров в приводе клапанов."),
    ))
    assert out[0][0].id == "p1"