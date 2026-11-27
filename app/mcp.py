"""MCP-сервер внутри FastAPI. Инструменты видят индекс и БД напрямую.

Привязка двигателя: Toolbox находится по ID сессии OpenCode из _meta.
Этот ID модель подделать не может, он не является аргументом инструмента.
"""

import json

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from .config import MCP_TOKEN
from .store import toolbox_for
from .tools import SCHEMAS

SESSION_KEY = "ai.opencode/sessionID"

PROTOCOL_VERSION = "2025-06-18"


def _session_id(body: dict) -> str | None:
    return (body.get("params") or {}).get("_meta", {}).get(SESSION_KEY)


def _tools(box) -> list[dict]:
    """Схемы в формате MCP: имя, описание, inputSchema — без обёртки OpenAI."""
    return [{"name": s["function"]["name"],
             "description": s["function"]["description"],
             "inputSchema": s["function"]["parameters"]} for s in box.schemas()]


def _all_tools() -> list[dict]:
    """Каталог без привязанной сессии. Что реально можно вызвать, режет box.call."""
    return [{"name": s["function"]["name"],
             "description": s["function"]["description"],
             "inputSchema": s["function"]["parameters"]} for s in SCHEMAS.values()]


def _dispatch(body: dict, box=None) -> dict:
    method = body.get("method")
    rpc_id = body.get("id")
    if method == "initialize":
        result = {"protocolVersion": PROTOCOL_VERSION,
                  "capabilities": {"tools": {}},
                  "serverInfo": {"name": "carmech", "version": "1"}}
    elif method == "tools/list":
        result = {"tools": _tools(box) if box is not None else _all_tools()}
    elif method == "tools/call":
        params = body.get("params") or {}
        answer = box.call(params.get("name", ""), params.get("arguments") or {})
        result = {"content": [{"type": "text", "text": json.dumps(answer, ensure_ascii=False)}],
                  "isError": "error" in answer}
    elif method and method.startswith("notifications/"):
        return {}
    else:
        return {"jsonrpc": "2.0", "id": rpc_id,
                "error": {"code": -32601, "message": f"method not found: {method}"}}
    return {"jsonrpc": "2.0", "id": rpc_id, "result": result}


def mount(app: FastAPI, token: str = MCP_TOKEN) -> None:
    """Регистрирует `/mcp` на приложении. Наружу не публикуется (см. docker-compose.yml)."""
    if not token:
        # Пустой токен принимал бы "Bearer " — это не авторизация, а её видимость.
        raise RuntimeError("MCP_TOKEN не задан: /mcp без токена не поднимается")

    @app.post("/mcp")
    def handle(request: Request, body: dict):
        if request.headers.get("Authorization") != f"Bearer {token}":
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        method = body.get("method") or ""
        # Уведомления MCP не имеют ответа: 202 и пустое тело.
        if method.startswith("notifications/"):
            return Response(status_code=202)
        sid = _session_id(body)
        box = toolbox_for(sid) if sid else None
        # OpenCode спрашивает initialize и tools/list при подключении, до создания сессии.
        if box is None and method not in ("initialize", "tools/list"):
            return JSONResponse({"error": "unknown_session"}, status_code=404)
        return _dispatch(body, box)
