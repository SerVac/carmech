from fastapi.testclient import TestClient
import json

from app import clients, main, mcp, runtime, store, vehicles

MANUAL = "manual-a"
EVIDENCE_ID = "ev-27"
TEXT = "Check the oil pressure sensor."


def search_result():
    return {"corpus_version": "rev-7", "pages": [{"evidence_id": EVIDENCE_ID,
        "manual": MANUAL, "pdf_page": 27,
        "matched_fragments": [{"text": TEXT}]}]}


def good_quote(payload):
    assert payload["engine_model"] == vehicles.engine_of("T792HO98")
    assert payload["evidence_id"] == EVIDENCE_ID
    return {"quote_supported": True, "normative_confirmed": False}


def test_vehicles_are_listed():
    response = TestClient(main.app).get("/api/vehicles")
    assert response.status_code == 200
    body = response.json()
    assert len(body) == 50
    assert body[0]["label"]


def test_check_failed_never_reaches_the_model(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(runtime, "chat", lambda *args, **kwargs: (_ for _ in ()).throw(
        AssertionError("model must not run for a failed check")))
    monkeypatch.setattr(clients, "diagnose", lambda vehicle, session: {
        "vehicle_id": vehicle, "session_id": session, "status": "check_failed", "anomaly_type": None,
        "anomaly_title": None, "anomaly_score": None, "confidence": None,
        "signal_quality": "bad", "description": "bad recording", "model_version": "mock-v1",
    })
    response = TestClient(main.app).post("/api/check", json={"vehicle_id": "H142OX78", "session_id": "S-0113"})
    assert response.status_code == 200
    assert response.json()["mode"] == "fixed"


def test_warning_quality_is_flagged_doubtful(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    seen = {}
    monkeypatch.setattr(runtime, "chat", lambda messages, box: seen.setdefault("prompt", messages[0]["content"]) or "answer")
    monkeypatch.setattr(clients, "diagnose", lambda vehicle, session: {
        "vehicle_id": vehicle, "session_id": session, "status": "anomaly", "anomaly_type": "F04",
        "anomaly_title": "Knock", "anomaly_score": 0.64, "confidence": 0.66,
        "signal_quality": "warning", "description": "noise", "model_version": "mock-v1",
    })
    response = TestClient(main.app).post("/api/check", json={"vehicle_id": "M739BA198", "session_id": "S-0103"})
    assert response.status_code == 200
    assert response.json()["doubtful"] is True
    assert "warning" in seen["prompt"]


def _diagnosis(status, quality="good"):
    return lambda vehicle, session: {
        "vehicle_id": vehicle, "session_id": session, "status": status,
        "anomaly_type": "F02" if status == "anomaly" else None, "anomaly_title": None,
        "anomaly_score": 0.85 if status == "anomaly" else None,
        "confidence": 0.91 if status == "anomaly" else None,
        "signal_quality": quality, "description": "knock", "model_version": "mock-v1",
    }


def _check_with_question(monkeypatch, tmp_path, vehicle, session, diagnosis):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(clients, "diagnose", diagnosis)
    seen = {}

    def fake_chat(messages, box):
        seen.update(prompt=messages[0]["content"], mode=box.gate.mode, allowed=box.gate.allowed)
        return "answer"

    monkeypatch.setattr(runtime, "chat", fake_chat)
    response = TestClient(main.app).post("/api/check", json={
        "vehicle_id": vehicle, "session_id": session, "text": "  Можно ехать?  "})
    return response, seen


def test_anomaly_with_question_sends_result_and_question_in_one_prompt(monkeypatch, tmp_path):
    response, seen = _check_with_question(monkeypatch, tmp_path, "T792HO98", "S-0043", _diagnosis("anomaly"))
    assert response.status_code == 200
    assert response.json()["mode"] == "anomaly"
    assert seen["mode"] == "anomaly"
    assert "F02" in seen["prompt"] and "0.85" in seen["prompt"]
    assert "Вопрос механика: Можно ехать?" in seen["prompt"]


def test_normal_check_with_question_goes_to_model_without_ticket_tool(monkeypatch, tmp_path):
    response, seen = _check_with_question(monkeypatch, tmp_path, "P456AT178", "S-0001", _diagnosis("normal"))
    assert response.status_code == 200
    assert response.json()["mode"] == "ask"
    assert seen["mode"] == "ask" and "create_ticket" not in seen["allowed"]
    assert "Вопрос механика: Можно ехать?" in seen["prompt"]
    assert "create_ticket" not in seen["prompt"]
    # create_ticket запрещён гейтом: обещать черновик нельзя, box.draft останется пустым.
    assert "Черновик заявки не готовь" in seen["prompt"]


def test_ask_never_offers_a_ticket_draft(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(clients, "diagnose", _diagnosis("anomaly"))
    seen = {}
    monkeypatch.setattr(runtime, "chat",
                        lambda messages, box: seen.setdefault("prompt", messages[0]["content"]) or "answer")
    response = TestClient(main.app).post("/api/ask", json={
        "vehicle_id": "T792HO98", "session_id": "S-0043", "text": "Можно ехать?"})
    assert response.status_code == 200
    assert "create_ticket" not in seen["prompt"]
    assert "Черновик заявки не готовь" in seen["prompt"]
    # Здесь get_diagnosis разрешён: это единственный способ узнать результат проверки.
    assert "get_diagnosis" not in seen["prompt"]


def test_ask_prompt_demands_quote_confirmation_and_keeps_the_question_last(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(clients, "diagnose", _diagnosis("anomaly"))
    seen = {}
    monkeypatch.setattr(runtime, "chat",
                        lambda messages, box: seen.setdefault("prompt", messages[0]["content"]) or "answer")
    TestClient(main.app).post("/api/ask", json={
        "vehicle_id": "T792HO98", "session_id": "S-0043", "text": "Можно ехать?"})
    prompt = seen["prompt"]
    # Без черновика подтверждение выдержки возможно только через mechanic_kb_quote.
    assert "mechanic_kb_quote" in prompt and "quote_supported" in prompt
    # Вопрос — последняя строка промпта, иначе модель теряет его в конце.
    assert prompt.endswith("Можно ехать?")
    assert prompt.splitlines()[-1] == "Вопрос механика: Можно ехать?"


def test_check_prompts_forbid_get_diagnosis_because_the_result_is_already_given(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(clients, "diagnose", _diagnosis("anomaly"))
    prompts = []
    monkeypatch.setattr(runtime, "chat",
                        lambda messages, box: prompts.append(messages[0]["content"]) or "answer")
    client = TestClient(main.app)
    client.post("/api/check", json={"vehicle_id": "T792HO98", "session_id": "S-0043"})
    client.post("/api/check", json={"vehicle_id": "T792HO98", "session_id": "S-0043",
                                    "text": "Можно ехать?"})
    assert len(prompts) == 2
    for prompt in prompts:
        # Диагноз уже передан текстом: единственное упоминание инструмента — запрет.
        assert "Диагноз уже в задании: get_diagnosis не вызывай" in prompt
        assert prompt.count("get_diagnosis") == 1


def test_anomaly_with_question_asks_for_draft_from_the_ticket_tool(monkeypatch, tmp_path):
    response, seen = _check_with_question(monkeypatch, tmp_path, "T792HO98", "S-0043", _diagnosis("anomaly"))
    assert response.status_code == 200
    assert "create_ticket" in seen["prompt"]


def test_anomaly_without_question_asks_for_draft_from_the_ticket_tool(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(clients, "diagnose", _diagnosis("anomaly"))
    seen = {}
    monkeypatch.setattr(runtime, "chat",
                        lambda messages, box: seen.setdefault("prompt", messages[0]["content"]) or "answer")
    response = TestClient(main.app).post("/api/check", json={
        "vehicle_id": "T792HO98", "session_id": "S-0043"})
    assert response.status_code == 200
    assert response.json()["mode"] == "anomaly"
    assert "create_ticket" in seen["prompt"]


def test_normal_check_without_question_stays_fixed(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(clients, "diagnose", _diagnosis("normal"))
    monkeypatch.setattr(runtime, "chat", lambda *args, **kwargs: (_ for _ in ()).throw(
        AssertionError("model must not run for a normal check without a question")))
    response = TestClient(main.app).post("/api/check", json={"vehicle_id": "P456AT178", "session_id": "S-0001"})
    assert response.json()["mode"] == "fixed"
    assert response.json()["text"] == main.FIXED_NORMAL


def test_failed_or_bad_check_with_question_never_reaches_the_model(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(runtime, "chat", lambda *args, **kwargs: (_ for _ in ()).throw(
        AssertionError("model must not run for a failed check")))
    client = TestClient(main.app)
    for diagnosis in (_diagnosis("check_failed", "bad"), _diagnosis("anomaly", "bad")):
        monkeypatch.setattr(clients, "diagnose", diagnosis)
        response = client.post("/api/check", json={
            "vehicle_id": "H142OX78", "session_id": "S-0113", "text": "Можно ехать?"})
        assert response.status_code == 200
        assert response.json()["mode"] == "fixed"
        assert response.json()["text"] == main.FIXED_REPEAT


def test_ticket_is_revalidated_before_it_is_sent(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(main.verify.kb_client, "quote", good_quote)
    sent = {}
    monkeypatch.setattr(clients, "create_ticket", lambda payload: sent.update(payload) or {"ticket_id": "TKT-0007"})
    engine = vehicles.engine_of("T792HO98")
    store.save_draft("T792HO98", "S-0043", {
        "vehicle_id": "T792HO98", "session_id": "S-0043", "anomaly_type": "F02",
        "conclusion": "Low oil pressure", "urgency": "high", "operations": ["Check sensor"],
        "spare_parts": [], "corpus_version": "rev-7",
        "evidence": {EVIDENCE_ID: {"manual": MANUAL, "pdf_page": 27, "corpus_version": "rev-7"}},
        "references": [{"engine_model": engine, "evidence_id": EVIDENCE_ID,
                        "manual": MANUAL, "pdf_page": 27, "text": TEXT}],
    })
    response = TestClient(main.app).post("/api/tickets", json={"vehicle_id": "T792HO98", "session_id": "S-0043"})
    assert response.status_code == 200
    assert response.json()["ticket_id"] == "TKT-0007"
    assert sent["urgency"] == "high"
    assert sent["references"] == [{"manual": MANUAL, "pdf_page": 27}]


def test_old_ticket_reference_is_readable_but_cannot_be_sent(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    sent = []
    monkeypatch.setattr(clients, "create_ticket", lambda payload: sent.append(payload))
    store.save_draft("T792HO98", "S-0043", {
        "vehicle_id": "T792HO98", "session_id": "S-0043", "conclusion": "x",
        "operations": ["y"], "references": [{"manual": MANUAL, "pdf_page": 27}],
    })
    assert store.latest_draft("T792HO98", "S-0043")["references"][0]["manual"] == MANUAL
    response = TestClient(main.app).post("/api/tickets", json={"vehicle_id": "T792HO98", "session_id": "S-0043"})
    assert response.status_code == 422
    assert sent == []


def test_ticket_without_draft_is_404(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    response = TestClient(main.app).post("/api/tickets", json={"vehicle_id": "T792HO98", "session_id": "S-0043"})
    assert response.status_code == 404


def test_ticket_quote_timeout_returns_503_and_is_not_sent(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(main.verify.kb_client, "quote", lambda payload: (_ for _ in ()).throw(TimeoutError("base timeout")))
    sent = []
    monkeypatch.setattr(clients, "create_ticket", lambda payload: sent.append(payload))
    engine = vehicles.engine_of("T792HO98")
    store.save_draft("T792HO98", "S-0043", {
        "vehicle_id": "T792HO98", "session_id": "S-0043", "conclusion": "x",
        "operations": ["y"], "evidence": {EVIDENCE_ID: {"manual": MANUAL, "pdf_page": 27}},
        "references": [{"engine_model": engine, "evidence_id": EVIDENCE_ID,
                        "manual": MANUAL, "pdf_page": 27, "text": TEXT}],
    })
    response = TestClient(main.app).post("/api/tickets", json={"vehicle_id": "T792HO98", "session_id": "S-0043"})
    assert response.status_code == 503
    assert sent == []


def test_check_rejects_unknown_vehicle(monkeypatch):
    monkeypatch.setattr(clients, "diagnose", lambda vehicle, session: (_ for _ in ()).throw(LookupError("not found")))
    response = TestClient(main.app).post("/api/check", json={"vehicle_id": "NOPE", "session_id": "S-0001"})
    assert response.status_code == 404


def test_draft_from_check_reaches_ticket_endpoint_after_quote_verification(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(clients, "diagnose", lambda vehicle, session: {
        "vehicle_id": vehicle, "session_id": session, "status": "anomaly", "anomaly_type": "F02",
        "anomaly_title": "Low oil pressure", "anomaly_score": 0.85, "confidence": 0.91,
        "signal_quality": "good", "description": "knock", "model_version": "mock-v1",
    })
    monkeypatch.setattr(main.verify.kb_client, "search", lambda engine, text, limit=4: search_result())
    monkeypatch.setattr(main.verify.kb_client, "quote", good_quote)

    def fake_chat(messages, box):
        box.call("search_manual", {"query": "low oil pressure"})
        box.call("create_ticket", {
            "conclusion": "Low oil pressure", "operations": ["Check sensor"], "spare_parts": [],
            "references": [{"engine_model": box.engine_model, "evidence_id": EVIDENCE_ID,
                            "manual": MANUAL, "pdf_page": 27, "text": TEXT}],
        })
        return "See page 27."

    monkeypatch.setattr(runtime, "chat", fake_chat)
    sent = {}
    monkeypatch.setattr(clients, "create_ticket", lambda payload: sent.update(payload) or {"ticket_id": "TKT-0042"})
    client = TestClient(main.app)
    checked = client.post("/api/check", json={"vehicle_id": "T792HO98", "session_id": "S-0043"})
    assert checked.status_code == 200
    assert checked.json()["draft"]["urgency"] == "high"
    assert checked.json()["draft"]["anomaly_type"] == "F02"
    ticket = client.post("/api/tickets", json={"vehicle_id": "T792HO98", "session_id": "S-0043"})
    assert ticket.status_code == 200
    assert ticket.json()["ticket_id"] == "TKT-0042"
    assert sent["references"] == [{"manual": MANUAL, "pdf_page": 27}]


def test_check_and_ask_keep_distinct_mcp_modes_after_sqlite_restore(monkeypatch, tmp_path):
    from fastapi import FastAPI

    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    anomaly = {
        "vehicle_id": "T792HO98", "session_id": "S-0043", "status": "anomaly",
        "anomaly_type": "F02", "anomaly_score": 0.85, "confidence": 0.91,
        "signal_quality": "good", "description": "knock", "model_version": "mock-v1",
    }
    monkeypatch.setattr(clients, "diagnose", lambda vehicle, session: {**anomaly,
                                                                       "vehicle_id": vehicle,
                                                                       "session_id": session})
    rpc_app = FastAPI()
    mcp.mount(rpc_app, token="test-token")
    observed = []
    headers = {"Authorization": "Bearer test-token",
               "Accept": "application/json, text/event-stream"}

    with TestClient(rpc_app) as rpc_client:
        def fake_chat(messages, box):
            opencode_id = "opencode-mode-recovery"
            store.bind_session(opencode_id, box.vehicle_id, box.session_id,
                               box.result, box=box, rule=box.gate, prompt_id="boundary")
            # Rebuild from SQLite before MCP discovery and calls, as on web restart.
            store._boxes.clear()

            def call(method, params):
                return rpc_client.post("/mcp", headers=headers, json={
                    "jsonrpc": "2.0", "id": 1, "method": method,
                    "params": {**params, "_meta": {mcp.SESSION_KEY: opencode_id}},
                })

            listed = call("tools/list", {})
            names = sorted(item["name"] for item in listed.json()["result"]["tools"])
            observed.append((box.gate.mode, names))
            create = call("tools/call", {"name": "create_ticket", "arguments": {
                "conclusion": "check", "operations": ["inspect"], "references": []}})
            create_result = json.loads(create.json()["result"]["content"][0]["text"])
            observed.append((box.gate.mode, create_result))
            if box.gate.mode == "ask":
                diagnosis = call("tools/call", {"name": "get_diagnosis", "arguments": {
                    "vehicle_id": box.vehicle_id, "session_id": box.session_id}})
                observed.append(("diagnosis", json.loads(
                    diagnosis.json()["result"]["content"][0]["text"])["anomaly_type"]))
            return "Static explanation"

        monkeypatch.setattr(runtime, "chat", fake_chat)
        api = TestClient(main.app)
        checked = api.post("/api/check", json={"vehicle_id": "T792HO98", "session_id": "S-0043"})
        asked = api.post("/api/ask", json={"vehicle_id": "T792HO98", "session_id": "S-0043",
                                           "text": "What should I check?"})

        assert checked.status_code == asked.status_code == 200
        assert observed[0] == ("anomaly", ["create_ticket", "mechanic_kb_quote", "search_manual"])
        assert observed[1][0] == "anomaly" and observed[1][1]["status"] == "rejected"
        assert observed[2] == ("ask", ["get_diagnosis", "mechanic_kb_quote", "search_manual"])
        assert observed[3] == ("ask", {"error": "not_allowed"})
        assert observed[4] == ("diagnosis", "F02")

        bad = {**anomaly, "session_id": "S-BAD", "signal_quality": "bad"}
        monkeypatch.setattr(clients, "diagnose", lambda vehicle, session: {**bad,
                                                                           "vehicle_id": vehicle,
                                                                           "session_id": session})
        blocked_check = api.post("/api/check", json={"vehicle_id": "T792HO98", "session_id": "S-BAD"})
        blocked_ask = api.post("/api/ask", json={"vehicle_id": "T792HO98", "session_id": "S-BAD",
                                                 "text": "diagnose"})
        assert blocked_check.json()["mode"] == "fixed"
        assert "непригодна" in blocked_ask.json()["text"].lower()
        assert len(observed) == 5


def test_all_tickets_shows_draft_and_exactly_what_was_sent(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(main.verify.kb_client, "quote", good_quote)
    sent = {}
    monkeypatch.setattr(clients, "create_ticket", lambda payload: sent.update(payload) or {"ticket_id": "TKT-1"})
    assert TestClient(main.app).get("/api/tickets").json() == []
    engine = vehicles.engine_of("T792HO98")
    store.save_draft("T792HO98", "S-0043", {
        "vehicle_id": "T792HO98", "session_id": "S-0043", "anomaly_type": "F02",
        "conclusion": "Low oil pressure", "urgency": "high", "operations": ["Check sensor"],
        "spare_parts": [], "corpus_version": "rev-7",
        "evidence": {EVIDENCE_ID: {"manual": MANUAL, "pdf_page": 27, "corpus_version": "rev-7"}},
        "references": [{"engine_model": engine, "evidence_id": EVIDENCE_ID,
                        "manual": MANUAL, "pdf_page": 27, "text": TEXT}],
    })
    client = TestClient(main.app)
    response = client.post("/api/tickets", json={"vehicle_id": "T792HO98", "session_id": "S-0043"})
    assert response.status_code == 200
    body = client.get("/api/tickets").json()
    assert len(body) == 2
    assert [t["ticket_id"] for t in body] == ["TKT-1", None]
    assert body[0]["id"] > body[1]["id"]
    assert body[0]["payload"] == sent
    assert "evidence" not in body[0]["payload"]
    assert "corpus_version" not in body[0]["payload"]
    assert body[1]["payload"]["corpus_version"] == "rev-7"


def test_vehicles_expose_engine_sessions_and_latest_status():
    body = TestClient(main.app).get("/api/vehicles").json()
    first = next(vehicle for vehicle in body if vehicle["sessions"])
    assert first["make"] and first["engine_model"] and first["label"]
    assert first["latest_status"] in {"normal", "anomaly", "check_failed"}
    checked = [s["checked_at"] for s in first["sessions"]]
    assert checked == sorted(checked, reverse=True)
    assert "anomaly_score" in first["sessions"][0] and "model_version" in first["sessions"][0]


def test_pages_and_static_assets_are_served():
    client = TestClient(main.app)
    assert 'id="workspace"' in client.get("/").text
    assert client.get("/static/styles.css").status_code == 200
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/settings").status_code == 200
    assert client.get("/legacy").status_code == 200
