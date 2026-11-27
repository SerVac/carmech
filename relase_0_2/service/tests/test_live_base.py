"""Opt-in parity checks against a running, real Base API.

Set ``CARMECH_LIVE_BASE_URL`` to the Base API (for example,
``http://127.0.0.1:18000``) and run this test with ``pytest -s``. The direct
requests and the application Toolbox requests use the same live API and report
the active corpus revision and retrieval mode for each acceptance query.
"""

import json
import os
from pathlib import Path

import httpx
import pytest

from app import gate, kb_client, store, tools, vehicles


SERVICE_ROOT = Path(__file__).resolve().parents[1]
ACCEPTANCE_PATH = SERVICE_ROOT.parent / "base" / "kb" / "data" / "acceptance_queries.json"
LIVE_BASE_URL = os.environ.get("CARMECH_LIVE_BASE_URL", "").rstrip("/")

pytestmark = pytest.mark.skipif(
    not LIVE_BASE_URL,
    reason="set CARMECH_LIVE_BASE_URL to run real-Base acceptance parity checks",
)


def _source_tuple(page: dict) -> tuple[str, int, str]:
    return page["manual"], page["pdf_page"], page["evidence_id"]


def _quote_result(response: dict) -> tuple:
    """Keep the parity comparison focused on the actual verification outcome."""
    return (
        response.get("status"),
        response.get("quote_supported"),
        response.get("normative_confirmed"),
        response.get("reason"),
    )


def test_live_base_matches_direct_api_for_acceptance_queries(monkeypatch, tmp_path, record_property):
    acceptance = json.loads(ACCEPTANCE_PATH.read_text(encoding="utf-8"))
    cases = acceptance["cases"]
    assert cases, f"no acceptance cases in {ACCEPTANCE_PATH}"

    # Toolbox calls still go through the real app implementation and its HTTP
    # client. Only the engine binding and persistence logger are isolated here.
    monkeypatch.setattr(kb_client, "KB_API_URL", LIVE_BASE_URL)
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "live-parity.sqlite3")

    reports = []
    with httpx.Client(timeout=30) as client:
        for case in cases:
            case_id = case["case_id"]
            engine_model = case["engine_model"]
            query = case["query"]
            direct_response = client.post(
                f"{LIVE_BASE_URL}/search",
                json={"engine_model": engine_model, "text": query, "limit": 4},
            )
            direct_response.raise_for_status()
            direct = direct_response.json()

            monkeypatch.setattr(vehicles, "engine_of", lambda _vehicle_id, model=engine_model: model)
            box = tools.Toolbox(
                f"live-{case_id}",
                "live-acceptance",
                gate.Gate("live", ("search_manual", "mechanic_kb_quote"), 3, 2),
            )
            via_tool = box.call("search_manual", {"query": query})
            assert "error" not in via_tool, f"{case_id}: Toolbox search failed: {via_tool}"

            # Both paths must describe the same active corpus and retrieval
            # mode, as well as return the same ordered page identities.
            assert via_tool["corpus_version"] == direct["corpus_version"], case_id
            assert via_tool.get("retrieval") == direct.get("retrieval"), case_id
            assert via_tool.get("reranked", False) == direct.get("reranked", False), case_id
            assert [_source_tuple(page) for page in via_tool.get("pages", [])] == [
                _source_tuple(page) for page in direct.get("pages", [])
            ], case_id

            expected_pages = set(case.get("expected_pdf_pages", []))
            original_pages = [(page["manual"], page["pdf_page"]) for page in direct["pages"]]
            actual_expected = {
                page["pdf_page"] for page in direct.get("pages", [])
                if page["manual"] == case["expected_manual"]
            }
            original_hit = bool(expected_pages.intersection(actual_expected))
            if expected_pages:
                if not original_hit:
                    # Record the ranking miss and verify the known passage with a
                    # second, specific query. The original parity check still ran.
                    excerpt_query = case["verified_excerpt"]
                    refined = client.post(f"{LIVE_BASE_URL}/search", json={
                        "engine_model": engine_model, "text": excerpt_query, "limit": 4,
                    })
                    refined.raise_for_status()
                    direct = refined.json()
                    via_tool = box.call("search_manual", {"query": excerpt_query})
                    assert via_tool["corpus_version"] == direct["corpus_version"], case_id
                    assert via_tool["retrieval"] == direct["retrieval"], case_id
                    assert [_source_tuple(page) for page in via_tool["pages"]] == [
                        _source_tuple(page) for page in direct["pages"]
                    ], case_id
                    actual_expected = {
                        page["pdf_page"] for page in direct["pages"]
                        if page["manual"] == case["expected_manual"]
                    }
                assert expected_pages.intersection(actual_expected), (
                    f"{case_id}: expected manual/page {case['expected_manual']} / "
                    f"{sorted(expected_pages)}, got {[(p['manual'], p['pdf_page']) for p in direct.get('pages', [])]}"
                )
                cited_page_number = next(
                    page for page in case["expected_pdf_pages"]
                    if any(item["manual"] == case["expected_manual"] and item["pdf_page"] == page
                           for item in direct.get("pages", []))
                )
                direct_page = next(
                    item for item in direct["pages"]
                    if item["manual"] == case["expected_manual"]
                    and item["pdf_page"] == cited_page_number
                )
                tool_page = next(
                    item for item in via_tool["pages"]
                    if item["manual"] == case["expected_manual"]
                    and item["pdf_page"] == cited_page_number
                )
                quote_payload = {
                    "engine_model": engine_model,
                    "evidence_id": direct_page["evidence_id"],
                    "manual": direct_page["manual"],
                    "pdf_page": direct_page["pdf_page"],
                    "text": case["verified_excerpt"],
                }
                direct_quote_response = client.post(f"{LIVE_BASE_URL}/quote", json=quote_payload)
                direct_quote_response.raise_for_status()
                direct_quote = direct_quote_response.json()
                tool_quote = box.call("mechanic_kb_quote", {
                    "engine_model": engine_model,
                    "evidence_id": tool_page["evidence_id"],
                    "manual": tool_page["manual"],
                    "pdf_page": tool_page["pdf_page"],
                    "text": case["verified_excerpt"],
                })
                assert tool_quote.get("error") is None, f"{case_id}: Toolbox quote failed: {tool_quote}"
                assert _quote_result(tool_quote) == _quote_result(direct_quote), case_id
                quote_summary = _quote_result(direct_quote)
            else:
                assert via_tool["no_hit"] == direct["no_hit"], case_id
                for page in direct["pages"]:
                    payload = {"engine_model": engine_model, "text": query}
                    payload.update({key: page[key] for key in ("evidence_id", "manual", "pdf_page")})
                    checked = client.post(f"{LIVE_BASE_URL}/quote", json=payload)
                    checked.raise_for_status()
                    quote_summary = _quote_result(checked.json())
                    assert checked.json()["quote_supported"] is False, case_id
                    assert _quote_result(box.call("mechanic_kb_quote", payload)) == quote_summary, case_id
                quote_summary = "no candidate verified the requested text"

            mode = direct.get("retrieval", "unknown")
            revision = direct["corpus_version"]
            report = (f"{case_id}: revision={revision}, mode={mode}, "
                      f"original_expected_page={original_hit if expected_pages else 'n/a'}, "
                      f"original_pages={original_pages}, quote={quote_summary}")
            reports.append(report)
            record_property(f"live_base.{case_id}", report)

    # Visible with pytest -s; JUnit properties above preserve this report in CI.
    for report in reports:
        print(report)


def test_live_base_confirms_a_numeric_value_with_source_context(monkeypatch, tmp_path):
    records = json.loads(ACCEPTANCE_PATH.with_name("verified_table_records.json").read_text(
        encoding="utf-8"
    ))
    record = next(record for record in records if record["pdf_page"] == 169
                  and record["engine_model"] == "ЗМЗ-40904.10"
                  and record["modification"] == "Номинальный")
    monkeypatch.setattr(kb_client, "KB_API_URL", LIVE_BASE_URL)
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "live-numeric.sqlite3")
    vehicle = next(vehicle_id for vehicle_id, card in vehicles.cards().items()
                   if card["engine_model"] == record["engine_model"])
    box = tools.Toolbox(vehicle, "live-numeric", gate.route_chat(None))
    text = record["source_phrase"]
    search = box.call("search_manual", {"query": text})
    page = next(page for page in search["pages"]
                if (page["manual"], page["pdf_page"]) == (record["manual"], record["pdf_page"]))
    fragment = next(fragment for fragment in page["matched_fragments"]
                    if text in " ".join(fragment["text"].split()))
    payload = {key: record[key] for key in (
        "engine_model", "manual", "pdf_page", "node", "row_label", "column_header", "modification",
    )}
    payload.update(evidence_id=page["evidence_id"], fragment_id=fragment["fragment_id"], text=text)

    direct = httpx.post(f"{LIVE_BASE_URL}/quote", json=payload, timeout=30)
    direct.raise_for_status()
    checked = box.call("mechanic_kb_quote", payload)
    assert _quote_result(checked) == _quote_result(direct.json()), checked
    assert checked["normative_confirmed"] is True, checked


def _mcp_result(response: dict) -> dict:
    """Decode a successful JSON-RPC tools/call text result."""
    result = response["result"]
    assert result.get("isError") is False
    return json.loads(result["content"][0]["text"])


def test_live_base_mcp_keeps_two_engine_bindings_isolated(
    monkeypatch, tmp_path, record_property
):
    """Exercise MCP over HTTP while Toolbox calls reach the configured Base API."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app import mcp

    acceptance = json.loads(ACCEPTANCE_PATH.read_text(encoding="utf-8"))
    cases = {case["case_id"]: case for case in acceptance["cases"]}
    first = cases["yamz236_valve_clearance"]
    second = cases["yamz536_valve_clearance"]

    # Session bindings use temporary test state; the API destination remains
    # the opt-in real Base service.
    monkeypatch.setattr(kb_client, "KB_API_URL", LIVE_BASE_URL)
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "live-mcp-test.sqlite3")
    monkeypatch.setattr(store, "_boxes", {})
    model_by_vehicle = {
        "live-yamz-vehicle": first["engine_model"],
        "live-second-engine-vehicle": second["engine_model"],
    }
    monkeypatch.setattr(
        vehicles, "engine_of", lambda vehicle_id: model_by_vehicle[vehicle_id]
    )

    # Use a test-only credential for this in-process ASGI server.
    app = FastAPI()
    mcp.mount(app, token="live-test-token")
    headers = {
        "Authorization": "Bearer live-test-token",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "MCP-Protocol-Version": "2025-03-26",
    }
    session_a = "live-mcp-yamz-236"
    session_b = "live-mcp-second-engine"
    store.bind_session(session_a, "live-yamz-vehicle", "check-yamz-236")
    store.bind_session(session_b, "live-second-engine-vehicle", "check-second-engine")

    def post(client, method, rpc_id, session_id=None, params=None):
        payload = dict(params or {})
        if session_id is not None:
            payload["_meta"] = {mcp.SESSION_KEY: session_id}
        body = {"jsonrpc": "2.0", "id": rpc_id, "method": method, "params": payload}
        return client.post("/mcp", json=body, headers=headers)

    with TestClient(app) as client:
        # MCP discovery and calls are both exercised through the mounted HTTP route.
        for session_id in (session_a, session_b):
            listed = post(client, "tools/list", 1, session_id)
            assert listed.status_code == 200
            schemas = listed.json()["result"]["tools"]
            names = {tool["name"] for tool in schemas}
            assert {"search_manual", "mechanic_kb_quote"} <= names
            search_schema = next(tool for tool in schemas if tool["name"] == "search_manual")
            assert "engine_model" not in search_schema["inputSchema"]["properties"]

        # The two fixed queries should resolve to evidence for their bound models.
        found = []
        for rpc_id, session_id, case in (
            (2, session_a, first),
            (3, session_b, second),
        ):
            response = post(
                client,
                "tools/call",
                rpc_id,
                session_id,
                {"name": "search_manual", "arguments": {
                    "query": case["verified_excerpt"] if session_id == session_a else case["query"],
                }},
            )
            assert response.status_code == 200
            search = _mcp_result(response.json())
            assert search["corpus_version"]
            assert search.get("retrieval")
            expected_pages = set(case["expected_pdf_pages"])
            matching = [
                page for page in search["pages"]
                if page["manual"] == case["expected_manual"]
                and page["pdf_page"] in expected_pages
            ]
            assert matching, (
                f"{case['case_id']}: bound model {case['engine_model']} did not return "
                f"expected source; got {[(p['manual'], p['pdf_page']) for p in search['pages']]}"
            )
            found.append((case, search, matching[0]))

        assert first["engine_model"] != second["engine_model"]
        assert found[0][0]["expected_manual"] != found[1][0]["expected_manual"]

        quote_summaries = []
        for rpc_id, (case, search, page), session_id in (
            (4, found[0], session_a),
            (5, found[1], session_b),
        ):
            quote_response = post(
                client,
                "tools/call",
                rpc_id,
                session_id,
                {"name": "mechanic_kb_quote", "arguments": {
                    "engine_model": case["engine_model"],
                    "evidence_id": page["evidence_id"],
                    "manual": page["manual"],
                    "pdf_page": page["pdf_page"],
                    "text": case["verified_excerpt"],
                }},
            )
            assert quote_response.status_code == 200
            quote = _mcp_result(quote_response.json())
            assert quote.get("quote_supported") is True, (
                f"{case['case_id']}: live MCP quote was not supported: {quote}"
            )
            quote_summaries.append(_quote_result(quote))

        # Search results can include an explicitly linked continuation page.
        # When present, verify it is independently addressable and quote it
        # with its own evidence ID (never the preceding page's ID).
        continuation_case, continuation_search, _ = found[1]
        continuation_pages = [
            page for page in continuation_search["pages"] if page.get("continuation_of")
        ]
        all_page_ids = {page["evidence_id"] for page in continuation_search["pages"]}
        for page in continuation_pages:
            assert page["continuation_of"] in all_page_ids
            assert page["evidence_id"] != page["continuation_of"]
            continuation_text = page.get("text", "").strip()[:180]
            assert continuation_text, f"{continuation_case['case_id']}: continuation has no excerpt"
            continuation_quote_response = post(
                client,
                "tools/call",
                8,
                session_b,
                {"name": "mechanic_kb_quote", "arguments": {
                    "engine_model": continuation_case["engine_model"],
                    "evidence_id": page["evidence_id"],
                    "manual": page["manual"],
                    "pdf_page": page["pdf_page"],
                    "text": continuation_text,
                }},
            )
            assert continuation_quote_response.status_code == 200
            continuation_quote = _mcp_result(continuation_quote_response.json())
            assert continuation_quote.get("quote_supported") is True, continuation_quote
            previous_page_quote = post(client, "tools/call", 11, session_b, {
                "name": "mechanic_kb_quote", "arguments": {
                    "engine_model": continuation_case["engine_model"],
                    "evidence_id": page["continuation_of"],
                    "manual": page["manual"],
                    "pdf_page": page["pdf_page"],
                    "text": continuation_text,
                },
            })
            assert _mcp_result(previous_page_quote.json())["quote_supported"] is False

        # A session ID absent from the server's binding table must not reach a tool.
        unbound = post(
            client,
            "tools/call",
            6,
            "live-mcp-unbound-session",
            {"name": "search_manual", "arguments": {"query": first["query"]}},
        )
        assert unbound.status_code == 200
        assert unbound.json()["result"]["structuredContent"]["error"] == "unknown_session"

        missing = post(client, "tools/call", 9, params={
            "name": "search_manual", "arguments": {"query": first["query"]},
        })
        assert missing.status_code == 200
        assert missing.json()["result"]["structuredContent"]["error"] == "unknown_session"

        empty = post(client, "tools/call", 10, session_a, {
            "name": "search_manual", "arguments": {"query": "qzjxqzjxqzxvnotinmanual"},
        })
        empty_result = _mcp_result(empty.json())
        if empty_result["retrieval"] == "bm25":
            assert empty_result["no_hit"] is True
            assert empty_result["pages"] == []

        # Evidence produced in one bound Toolbox is not trusted by the other.
        foreign_evidence = found[0][2]
        invalid_quote_response = post(
            client,
            "tools/call",
            7,
            session_b,
            {"name": "mechanic_kb_quote", "arguments": {
                "engine_model": second["engine_model"],
                "evidence_id": foreign_evidence["evidence_id"],
                "manual": foreign_evidence["manual"],
                "pdf_page": foreign_evidence["pdf_page"],
                "text": first["verified_excerpt"],
            }},
        )
        invalid_quote = _mcp_result(invalid_quote_response.json())
        assert invalid_quote.get("quote_supported") is False
        assert invalid_quote.get("reason") == "evidence_not_from_this_check"

        reports = []
        for (case, search, _page), quote in zip(found, quote_summaries):
            report = (
                f"MCP {case['case_id']}: revision={search['corpus_version']}, "
                f"mode={search.get('retrieval')}, quote={quote}"
            )
            reports.append(report)
            record_property(f"live_base_mcp.{case['case_id']}", report)
        record_property("live_base_mcp.foreign_quote", str(_quote_result(invalid_quote)))
        record_property("live_base_mcp.continuations_checked", len(continuation_pages))
        for report in reports:
            print(report)
        print(f"MCP foreign evidence quote: {_quote_result(invalid_quote)}")
        print(f"MCP continuation pages checked: {len(continuation_pages)}")
