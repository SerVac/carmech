from fastapi.testclient import TestClient
import pytest

import json

from app import mcp, store, tools, vehicles


@pytest.fixture
def mcp_client_factory():
    clients = []

    def create(app):
        client = TestClient(app)
        client.__enter__()
        clients.append(client)
        original_post = client.post

        def post(url, *args, **kwargs):
            headers = {"Accept": "application/json, text/event-stream"}
            headers.update(kwargs.pop("headers", {}) or {})
            return original_post(url, *args, headers=headers, **kwargs)

        client.post = post
        return client

    yield create
    for client in clients:
        client.__exit__(None, None, None)


def test_session_binds_engine_not_the_model(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    store.bind_session("ses_abc", "T792HO98", "S-0043")
    box = store.toolbox_for("ses_abc")
    assert isinstance(box, tools.Toolbox)
    assert box.vehicle_id == "T792HO98"
    assert box.engine_model == vehicles.engine_of("T792HO98")


def test_unknown_session_has_no_toolbox(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    assert store.toolbox_for("ses_forged") is None


def test_bound_session_keeps_diagnosis_for_urgency(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    store.bind_session("ses_b", "T792HO98", "S-0043",
                       {"status": "anomaly", "anomaly_type": "F02",
                        "anomaly_score": 0.85, "signal_quality": "good"})
    box = store.toolbox_for("ses_b")
    assert "create_ticket" in box.gate.allowed
    assert box.result["anomaly_type"] == "F02"


def test_mcp_rejects_missing_token(tmp_path, monkeypatch, mcp_client_factory):
    from fastapi import FastAPI
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    app = FastAPI()
    mcp.mount(app, token="secret")
    client = mcp_client_factory(app)
    assert client.post("/mcp", json={}).status_code == 401
    assert client.post("/mcp", json={}, headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_mcp_requires_known_session(tmp_path, monkeypatch, mcp_client_factory):
    from fastapi import FastAPI
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    app = FastAPI()
    mcp.mount(app, token="secret")
    client = mcp_client_factory(app)
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "search_manual", "arguments": {}}}
    response = client.post("/mcp", json=body, headers={"Authorization": "Bearer secret"})
    assert response.status_code == 200
    assert response.json()["result"]["isError"] is True
    assert json.loads(response.json()["result"]["content"][0]["text"]) == {"error": "unknown_session"}


def test_mcp_lists_only_allowed_tools(tmp_path, monkeypatch, mcp_client_factory):
    from fastapi import FastAPI
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    store.bind_session("ses_c", "T792HO98", "S-0043",
                       {"status": "anomaly", "anomaly_type": "F02",
                        "anomaly_score": 0.85, "signal_quality": "good"})
    app = FastAPI()
    mcp.mount(app, token="secret")
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list",
            "params": {"_meta": {mcp.SESSION_KEY: "ses_c"}}}
    r = mcp_client_factory(app).post("/mcp", json=body, headers={"Authorization": "Bearer secret"})
    assert r.status_code == 200
    names = [t["name"] for t in r.json()["result"]["tools"]]
    assert names == ["search_manual", "mechanic_kb_quote", "create_ticket"]


def test_mcp_session_key_is_the_documented_one():
    assert mcp.SESSION_KEY == "ai.opencode/sessionID"


def test_box_survives_between_mcp_calls(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    store.bind_session("ses_d", "T792HO98", "S-0043",
                       {"status": "anomaly", "anomaly_type": "F02",
                        "anomaly_score": 0.85, "signal_quality": "good"})
    first = store.toolbox_for("ses_d")
    first.searches_used = 2
    assert store.toolbox_for("ses_d") is first


def test_search_evidence_is_restored_after_box_rebuild(tmp_path, monkeypatch):
    from app import kb_client
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    store.bind_session("ses_persist", "T792HO98", "S-0043")
    monkeypatch.setattr(kb_client, "search", lambda *args, **kwargs: {
        "corpus_version": "rev-7", "pages": [{"evidence_id": "ev-persist",
            "manual": "manual-a", "pdf_page": 27, "matched_fragments": [{"text": "check"}]}]})
    original = store.toolbox_for("ses_persist")
    result = original.call("search_manual", {"query": "check"})
    assert result["pages"][0]["evidence_id"] == "ev-persist"

    store._boxes.clear()  # simulate a web restart while retaining the SQLite database
    rebuilt = store.toolbox_for("ses_persist")
    assert rebuilt is not original
    assert rebuilt.corpus_version == "rev-7"
    assert rebuilt.evidence["ev-persist"]["pdf_page"] == 27


def test_new_corpus_revision_clears_old_evidence(tmp_path, monkeypatch):
    from app import kb_client
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    store.bind_session("ses_revision", "T792HO98", "S-0043")
    responses = iter([
        {"corpus_version": "rev-old", "pages": [{"evidence_id": "ev-old",
            "manual": "manual-a", "pdf_page": 12, "matched_fragments": [{"text": "old"}]}]},
        {"corpus_version": "rev-new", "pages": [{"evidence_id": "ev-new",
            "manual": "manual-b", "pdf_page": 27, "matched_fragments": [{"text": "new"}]}]},
    ])
    monkeypatch.setattr(kb_client, "search", lambda *args, **kwargs: next(responses))
    box = store.toolbox_for("ses_revision")
    box.call("search_manual", {"query": "first"})
    box.call("search_manual", {"query": "second"})
    assert box.corpus_version == "rev-new"
    assert list(box.evidence) == ["ev-new"]
    version, saved = store.check_evidence("T792HO98", "S-0043")
    assert version == "rev-new"
    assert list(saved) == ["ev-new"]


def test_unbound_session_drops_the_box(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    store.bind_session("ses_e", "T792HO98", "S-0043")
    store.unbind_session("ses_e")
    assert store.toolbox_for("ses_e") is None


def test_latest_draft_reads_what_mcp_saved(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    assert store.latest_draft("T792HO98", "S-0043") is None
    store.save_draft("T792HO98", "S-0043", {"conclusion": "a"})
    store.save_draft("T792HO98", "S-0043", {"conclusion": "b"})
    assert store.latest_draft("T792HO98", "S-0043") == {"conclusion": "b"}


def test_mcp_lists_tools_before_any_session(tmp_path, monkeypatch, mcp_client_factory):
    """OpenCode Р·Р°РїСЂР°С€РёРІР°РµС‚ РєР°С‚Р°Р»РѕРі РїСЂРё РїРѕРґРєР»СЋС‡РµРЅРёРё, РґРѕ СЃРѕР·РґР°РЅРёСЏ СЃРµСЃСЃРёРё."""
    from fastapi import FastAPI
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    app = FastAPI()
    mcp.mount(app, token="secret")
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    r = mcp_client_factory(app).post("/mcp", json=body, headers={"Authorization": "Bearer secret"})
    assert r.status_code == 200
    assert [t["name"] for t in r.json()["result"]["tools"]] == [
        "get_diagnosis", "search_manual", "mechanic_kb_quote", "create_ticket"]


def test_mcp_initialize_needs_no_session(tmp_path, monkeypatch, mcp_client_factory):
    from fastapi import FastAPI
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    app = FastAPI()
    mcp.mount(app, token="secret")
    body = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-03-26", "capabilities": {},
        "clientInfo": {"name": "test-client", "version": "1"},
    }}
    r = mcp_client_factory(app).post("/mcp", json=body, headers={"Authorization": "Bearer secret"})
    assert r.status_code == 200
    assert r.json()["result"]["serverInfo"]["name"] == "carmech"


def test_mcp_endpoint_does_not_redirect_to_trailing_slash(tmp_path, monkeypatch, mcp_client_factory):
    from fastapi import FastAPI
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    app = FastAPI()
    mcp.mount(app, token="secret")
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    response = mcp_client_factory(app).post("/mcp", json=body,
                                            headers={"Authorization": "Bearer secret"})
    assert response.status_code == 200
    assert response.url.path == "/mcp"
    assert response.history == []


def test_mcp_endpoint_does_not_redirect_to_trailing_slash(tmp_path, monkeypatch, mcp_client_factory):
    from fastapi import FastAPI
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    app = FastAPI()
    mcp.mount(app, token="secret")
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    response = mcp_client_factory(app).post("/mcp", json=body,
                                            headers={"Authorization": "Bearer secret"})
    assert response.status_code == 200
    assert response.url.path == "/mcp"
    assert response.history == []


def test_mcp_notification_is_202(tmp_path, monkeypatch, mcp_client_factory):
    from fastapi import FastAPI
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    app = FastAPI()
    mcp.mount(app, token="secret")
    body = {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}
    assert mcp_client_factory(app).post("/mcp", json=body, headers={"Authorization": "Bearer secret"}).status_code == 202


def test_mcp_search_then_quote_uses_bound_vehicle_engine(tmp_path, monkeypatch, mcp_client_factory):
    from fastapi import FastAPI
    from app import kb_client, vehicles

    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    engine = vehicles.engine_of("T792HO98")
    store.bind_session("ses_quote", "T792HO98", "S-0043",
                       {"status": "anomaly", "anomaly_type": "F02",
                        "anomaly_score": 0.85, "signal_quality": "good"})
    monkeypatch.setattr(kb_client, "search", lambda actual_engine, text, limit: {
        "corpus_version": "rev-7", "pages": [{"evidence_id": "ev-1", "manual": "manual-a",
            "pdf_page": 27, "matched_fragments": [{"text": "Check oil pressure sensor."}]}]})
    quote_calls = []
    monkeypatch.setattr(kb_client, "quote", lambda payload: quote_calls.append(payload) or {
        "quote_supported": True, "normative_confirmed": False})
    app = FastAPI()
    mcp.mount(app, token="secret")
    client = mcp_client_factory(app)
    headers = {"Authorization": "Bearer secret"}

    def rpc(rpc_id, method, params):
        return client.post("/mcp", headers=headers, json={
            "jsonrpc": "2.0", "id": rpc_id, "method": method,
            "params": {**params, "_meta": {mcp.SESSION_KEY: "ses_quote"}},
        })

    listed = rpc(1, "tools/list", {})
    names = [tool["name"] for tool in listed.json()["result"]["tools"]]
    assert names == ["search_manual", "mechanic_kb_quote", "create_ticket"]

    searched = rpc(2, "tools/call", {"name": "search_manual", "arguments": {"query": "oil pressure"}})
    search_out = json.loads(searched.json()["result"]["content"][0]["text"])
    assert search_out["pages"][0]["pdf_page"] == 27
    assert search_out["pages"][0]["evidence_id"] == "ev-1"

    quoted = rpc(3, "tools/call", {"name": "mechanic_kb_quote", "arguments": {
        "engine_model": engine, "evidence_id": "ev-1", "manual": "manual-a",
        "pdf_page": 27, "text": "Check oil pressure sensor."}})
    quote_out = json.loads(quoted.json()["result"]["content"][0]["text"])
    assert quote_out["quote_supported"] is True
    assert quote_calls[0]["engine_model"] == engine
    assert quote_calls[0]["evidence_id"] == "ev-1"
    assert store.toolbox_for("ses_quote").confirmed_quotes == [{
        "text": "Check oil pressure sensor.", "manual": "manual-a", "pdf_page": 27,
        "evidence_id": "ev-1", "normative_confirmed": False, "quote_supported": True,
    }]


def test_mcp_bad_arguments_are_isolated_and_return_protocol_error(tmp_path, monkeypatch, mcp_client_factory):
    from fastapi import FastAPI
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    store.bind_session("ses_bad_args", "T792HO98", "S-0043",
                       {"status": "anomaly", "anomaly_type": "F02",
                        "anomaly_score": 0.85, "signal_quality": "good"})
    app = FastAPI()
    mcp.mount(app, token="secret")
    response = mcp_client_factory(app).post("/mcp", headers={"Authorization": "Bearer secret"}, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "search_manual", "arguments": {"query": "oil", "vehicle_id": "other"},
                   "_meta": {mcp.SESSION_KEY: "ses_bad_args"}},
    })
    assert response.status_code == 200
    assert response.json()["result"]["isError"] is True
    assert json.loads(response.json()["result"]["content"][0]["text"]) == {
        "error": "bad_arguments", "detail": "unexpected argument in arguments"}
    assert store.toolbox_for("ses_bad_args").searches_used == 0


def test_mcp_has_no_session_binding_refuses_call_but_lists_tools(tmp_path, monkeypatch, mcp_client_factory):
    from fastapi import FastAPI
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    app = FastAPI()
    mcp.mount(app, token="secret")
    client = mcp_client_factory(app)
    headers = {"Authorization": "Bearer secret"}
    listed = client.post("/mcp", headers=headers, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    assert listed.status_code == 200
    called = client.post("/mcp", headers=headers, json={
        "jsonrpc": "2.0", "id": 2, "method": "tools/call",
        "params": {"name": "search_manual", "arguments": {"query": "oil"}}})
    assert called.status_code == 200
    assert called.json()["result"]["isError"] is True
    assert json.loads(called.json()["result"]["content"][0]["text"]) == {"error": "unknown_session"}

