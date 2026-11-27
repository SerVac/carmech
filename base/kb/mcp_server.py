"""Read-only MCP tools for the knowledge-base HTTP API."""
from __future__ import annotations

import logging
import os
from typing import Any

import httpx
from mcp.server.fastmcp import FastMCP

logger = logging.getLogger(__name__)

API_URL = os.environ.get("KB_API_URL", "http://127.0.0.1:8000").rstrip("/")
API_TIMEOUT = httpx.Timeout(float(os.environ.get("KB_API_TIMEOUT_SECONDS", "45")))
mcp = FastMCP("mechanic-kb")


def _post(path: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Call one of the fixed, read-only API endpoints and return a safe result."""
    try:
        response = httpx.post(f"{API_URL}/{path}", json=payload, timeout=API_TIMEOUT)
    except httpx.TimeoutException:
        logger.warning("knowledge-base API timed out on /%s", path)
        return {"error": "knowledge_base_timeout", "message": "The knowledge-base request timed out."}
    except httpx.RequestError as exc:
        logger.warning("knowledge-base API unavailable on /%s (%s)", path, type(exc).__name__)
        return {"error": "knowledge_base_unavailable", "message": "The knowledge-base API is unavailable."}

    try:
        body = response.json()
    except ValueError:
        body = None
    if response.is_error:
        detail = body.get("detail") if isinstance(body, dict) else None
        code = detail.get("error") if isinstance(detail, dict) else None
        if response.status_code == 422 and code == "unknown_engine_model":
            return {
                "error": "unknown_engine_model",
                "message": "Choose an engine model supported by the knowledge base.",
            }
        logger.warning("knowledge-base API returned HTTP %d on /%s", response.status_code, path)
        if response.status_code >= 500:
            return {
                "error": "knowledge_base_unavailable",
                "http_status": response.status_code,
                "message": "The knowledge-base service is temporarily unavailable.",
            }
        return {
            "error": "knowledge_base_request_failed",
            "http_status": response.status_code,
            "message": "The knowledge-base request could not be completed.",
        }
    if not isinstance(body, dict):
        logger.warning("knowledge-base API returned invalid JSON on /%s", path)
        return {"error": "invalid_knowledge_base_response", "message": "The API returned an invalid response."}
    return body


@mcp.tool(name="search")
def search(engine_model: str, text: str, limit: int = 4) -> dict[str, Any]:
    """Search approved service-manual pages for an engine model.

    Returns source page identifiers, manual names, PDF page numbers, excerpts,
    and matching fragments. An empty result means the search found no page.
    """
    result = _post("search", {"engine_model": engine_model, "text": text, "limit": limit})
    return result


@mcp.tool(name="quote")
def quote(
    engine_model: str,
    evidence_id: str,
    text: str,
    manual: str | None = None,
    pdf_page: int | None = None,
    fragment_id: str | None = None,
    node: str | None = None,
    row_label: str | None = None,
    column_header: str | None = None,
    modification: str | None = None,
) -> dict[str, Any]:
    """Check whether text appears on a cited manual page.

    For numeric or table claims, pass the matching fragment ID and complete
    node, row, column, and modification context. The response separates quote
    support from confirmation of a normative value.
    """
    payload: dict[str, Any] = {
        "engine_model": engine_model,
        "evidence_id": evidence_id,
        "text": text,
    }
    optional = {
        "manual": manual,
        "pdf_page": pdf_page,
        "fragment_id": fragment_id,
        "node": node,
        "row_label": row_label,
        "column_header": column_header,
        "modification": modification,
    }
    payload.update({key: value for key, value in optional.items() if value is not None})
    result = _post("quote", payload)
    return result


if __name__ == "__main__":
    # MCP stdio owns stdout; keep application diagnostics on stderr.
    logging.basicConfig(level=logging.WARNING)
    mcp.run(transport="stdio")
