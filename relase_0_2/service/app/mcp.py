"""FastMCP tools mounted at the application boundary.

OpenCode V2 forwards its session ID in request metadata. The SDK preserves the
vendor metadata on ``Context.request_context.meta.model_extra``, which we use
to select the server-bound Toolbox for each call.
"""

import json
import hmac
from contextlib import asynccontextmanager
from functools import partial

import anyio
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from mcp import types
from mcp.server.fastmcp import Context, FastMCP
from pydantic import BaseModel, ConfigDict
from jsonschema import ValidationError, validate

from . import store
from .config import MCP_TOKEN

SESSION_KEY = "ai.opencode/sessionID"


class SourceReference(BaseModel):
    """Source shape shared by quote checks and ticket references."""

    model_config = ConfigDict(extra="forbid")

    engine_model: str
    evidence_id: str
    manual: str
    pdf_page: int
    text: str
    fragment_id: str | None = None
    node: str | None = None
    row_label: str | None = None
    column_header: str | None = None
    modification: str | None = None


def _session_id(meta) -> str | None:
    if meta is None:
        return None
    extra = getattr(meta, "model_extra", None)
    if isinstance(extra, dict):
        value = extra.get(SESSION_KEY)
    elif isinstance(meta, dict):
        value = meta.get(SESSION_KEY)
    else:
        value = None
    return value if isinstance(value, str) and value else None


def _invoke(session_id: str | None, name: str, arguments: dict) -> dict:
    box = store.toolbox_for(session_id) if session_id else None
    if box is None:
        return {"error": "unknown_session"}
    with box.turn_lock:
        # A call may have queued while the HTTP request was finishing.
        if store.toolbox_for(session_id) is not box:
            return {"error": "unknown_session"}
        try:
            return box.call(name, arguments)
        finally:
            store.save_turn_state(session_id, box)


async def _invoke_from_context(ctx: Context, name: str, arguments: dict) -> dict:
    session_id = _session_id(ctx.request_context.meta)
    return await anyio.to_thread.run_sync(partial(_invoke, session_id, name, arguments))


async def get_diagnosis(vehicle_id: str, session_id: str, ctx: Context) -> dict:
    return await _invoke_from_context(ctx, "get_diagnosis", {
        "vehicle_id": vehicle_id, "session_id": session_id})


async def search_manual(query: str, ctx: Context) -> dict:
    return await _invoke_from_context(ctx, "search_manual", {"query": query})


async def mechanic_kb_quote(engine_model: str, evidence_id: str, manual: str, pdf_page: int,
                            text: str, fragment_id: str | None = None,
                            node: str | None = None, row_label: str | None = None,
                            column_header: str | None = None, modification: str | None = None,
                            ctx: Context = None) -> dict:
    reference = SourceReference(engine_model=engine_model, evidence_id=evidence_id,
                                manual=manual, pdf_page=pdf_page, text=text,
                                **{key: value for key, value in {
        "fragment_id": fragment_id, "node": node, "row_label": row_label,
        "column_header": column_header, "modification": modification,
    }.items() if value is not None})
    args = reference.model_dump(exclude_none=True)
    return await _invoke_from_context(ctx, "mechanic_kb_quote", args)


async def create_ticket(conclusion: str, operations: list[str], references: list[SourceReference],
                        spare_parts: list[str] | None = None, ctx: Context = None) -> dict:
    args = {"conclusion": conclusion, "operations": operations,
            "references": [item.model_dump(exclude_none=True) if isinstance(item, SourceReference)
                           else SourceReference.model_validate(item).model_dump(exclude_none=True)
                           for item in references],
            "spare_parts": spare_parts or []}
    return await _invoke_from_context(ctx, "create_ticket", args)


def _allowed_for_request(meta) -> set[str]:
    sid = _session_id(meta)
    box = store.toolbox_for(sid) if sid else None
    # OpenCode discovers the catalog before it has a request-specific binding.
    return set(box.gate.allowed) if box is not None else {"get_diagnosis", "search_manual",
                                                          "mechanic_kb_quote", "create_ticket"}


def _new_sdk() -> FastMCP:
    sdk = FastMCP("carmech", host="0.0.0.0", streamable_http_path="/mcp",
                   stateless_http=True, json_response=True)
    sdk.add_tool(get_diagnosis, name="get_diagnosis")
    sdk.add_tool(search_manual, name="search_manual")
    sdk.add_tool(mechanic_kb_quote, name="mechanic_kb_quote")
    sdk.add_tool(create_ticket, name="create_ticket")

    @sdk._mcp_server.list_tools()
    async def list_tools(request: types.ListToolsRequest) -> list[types.Tool]:
        params = getattr(request, "params", None)
        allowed = _allowed_for_request(getattr(params, "meta", None))
        return [tool for tool in await sdk.list_tools() if tool.name in allowed]

    @sdk._mcp_server.call_tool(validate_input=False)
    async def call_tool(name: str, arguments: dict) -> types.CallToolResult:
        ctx = sdk.get_context()
        session_id = _session_id(ctx.request_context.meta)
        box = await anyio.to_thread.run_sync(store.toolbox_for, session_id) if session_id else None
        if box is None:
            answer = {"error": "unknown_session"}
        else:
            tool = next((item for item in await sdk.list_tools() if item.name == name), None)
            if tool is None:
                answer = {"error": "unknown_tool"}
            else:
                try:
                    # Validate the original JSON against the SDK-generated schema
                    # before FastMCP's typed argument conversion can discard extras.
                    schema = {**tool.inputSchema, "additionalProperties": False}
                    validate(instance=arguments or {}, schema=schema)
                except ValidationError as exc:
                    detail = ("unexpected argument in arguments"
                              if exc.validator == "additionalProperties"
                              else "invalid arguments")
                    answer = {"error": "bad_arguments", "detail": detail}
                else:
                    try:
                        answer = await sdk._tool_manager.call_tool(
                            name, arguments or {}, context=ctx, convert_result=False)
                        if not isinstance(answer, dict):
                            answer = {"error": "tool_failed"}
                    except Exception:
                        answer = {"error": "tool_failed"}
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=json.dumps(answer, ensure_ascii=False))],
            structuredContent=answer,
            isError="error" in answer,
        )

    return sdk


class _BearerAuth:
    """Keep the shared bearer token check local to the mounted MCP application."""

    def __init__(self, app, token: str):
        self.app = app
        self.token = token

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope.get("headers", ()))
            authorization = headers.get(b"authorization", b"").decode("latin-1")
            if not hmac.compare_digest(authorization, f"Bearer {self.token}"):
                response = JSONResponse({"error": "unauthorized"}, status_code=401)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def mount(app: FastAPI, token: str = MCP_TOKEN) -> None:
    """Mount the typed MCP SDK endpoint under ``/mcp``."""
    if not token:
        raise RuntimeError("MCP_TOKEN не задан: /mcp без токена не поднимается")
    sdk = _new_sdk()
    sdk_app = sdk.streamable_http_app()
    previous_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application):
        async with previous_lifespan(application):
            async with sdk.session_manager.run():
                yield

    # Starlette mount does not run the child's lifespan. Start the SDK manager
    # under the parent FastAPI lifespan so streamable HTTP sessions are active.
    app.router.lifespan_context = lifespan
    app.add_route("/mcp", _BearerAuth(sdk_app, token), methods=["GET", "POST", "DELETE"])
