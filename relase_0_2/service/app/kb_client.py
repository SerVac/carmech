"""Small HTTP client for the authoritative knowledge base API."""

import httpx

from .config import KB_API_TIMEOUT, KB_API_URL


def _post(path: str, payload: dict) -> dict:
    try:
        response = httpx.post(
            f"{KB_API_URL}{path}", json=payload, timeout=KB_API_TIMEOUT
        )
        response.raise_for_status()
    except httpx.TimeoutException as exc:
        raise TimeoutError("knowledge base request timed out") from exc
    except httpx.HTTPStatusError as exc:
        detail = exc.response.text[:500]
        raise RuntimeError(f"knowledge base returned {exc.response.status_code}: {detail}") from exc
    except httpx.HTTPError as exc:
        raise ConnectionError("knowledge base is unavailable") from exc
    return response.json()


def search(engine_model: str, text: str, limit: int = 4) -> dict:
    return _post("/search", {"engine_model": engine_model, "text": text, "limit": limit})


def quote(payload: dict) -> dict:
    return _post("/quote", payload)
