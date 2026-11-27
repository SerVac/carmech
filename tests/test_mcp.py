from fastapi.testclient import TestClient

from app import mcp, store, tools


def test_session_binds_engine_not_the_model(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    store.bind_session("ses_abc", "T792HO98", "S-0043")
    box = store.toolbox_for("ses_abc")
    assert isinstance(box, tools.Toolbox)
    assert box.vehicle_id == "T792HO98"
    assert box._manuals  # двигатель пришёл из карточки, а не из аргументов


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


def test_mcp_rejects_missing_token(tmp_path, monkeypatch):
    from fastapi import FastAPI
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    app = FastAPI()
    mcp.mount(app, token="secret")
    client = TestClient(app)
    assert client.post("/mcp", json={}).status_code == 401
    assert client.post("/mcp", json={}, headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_mcp_requires_known_session(tmp_path, monkeypatch):
    from fastapi import FastAPI
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    app = FastAPI()
    mcp.mount(app, token="secret")
    client = TestClient(app)
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "search_manual", "arguments": {}}}
    assert client.post("/mcp", json=body, headers={"Authorization": "Bearer secret"}).status_code == 404


def test_mcp_lists_only_allowed_tools(tmp_path, monkeypatch):
    from fastapi import FastAPI
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    store.bind_session("ses_c", "T792HO98", "S-0043",
                       {"status": "anomaly", "anomaly_type": "F02",
                        "anomaly_score": 0.85, "signal_quality": "good"})
    app = FastAPI()
    mcp.mount(app, token="secret")
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list",
            "params": {"_meta": {mcp.SESSION_KEY: "ses_c"}}}
    r = TestClient(app).post("/mcp", json=body, headers={"Authorization": "Bearer secret"})
    assert r.status_code == 200
    names = [t["name"] for t in r.json()["result"]["tools"]]
    assert names == ["search_manual", "create_ticket"]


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


def test_mcp_lists_tools_before_any_session(tmp_path, monkeypatch):
    """OpenCode запрашивает каталог при подключении, до создания сессии."""
    from fastapi import FastAPI
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    app = FastAPI()
    mcp.mount(app, token="secret")
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    r = TestClient(app).post("/mcp", json=body, headers={"Authorization": "Bearer secret"})
    assert r.status_code == 200
    assert [t["name"] for t in r.json()["result"]["tools"]] == ["get_diagnosis", "search_manual", "create_ticket"]


def test_mcp_initialize_needs_no_session(tmp_path, monkeypatch):
    from fastapi import FastAPI
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    app = FastAPI()
    mcp.mount(app, token="secret")
    body = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
    r = TestClient(app).post("/mcp", json=body, headers={"Authorization": "Bearer secret"})
    assert r.status_code == 200
    assert r.json()["result"]["serverInfo"]["name"] == "carmech"


def test_mcp_notification_is_202(tmp_path, monkeypatch):
    from fastapi import FastAPI
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    app = FastAPI()
    mcp.mount(app, token="secret")
    body = {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}
    assert TestClient(app).post("/mcp", json=body, headers={"Authorization": "Bearer secret"}).status_code == 202
