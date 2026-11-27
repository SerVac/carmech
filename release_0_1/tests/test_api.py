from fastapi.testclient import TestClient

from app import clients, main, runtime, store
from app.kb.index import PageIndex


def test_vehicles_are_listed():
    r = TestClient(main.app).get("/api/vehicles")
    assert r.status_code == 200
    body = r.json()
    assert len(body) == 50
    assert body[0]["label"]


def test_check_failed_never_reaches_the_model(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")

    def boom(*a, **k):
        raise AssertionError("модель вызвана при сбое записи")

    monkeypatch.setattr(runtime, "chat", boom)
    monkeypatch.setattr(clients, "diagnose", lambda v, s: {
        "vehicle_id": v, "session_id": s, "status": "check_failed", "anomaly_type": None,
        "anomaly_title": None, "anomaly_score": None, "confidence": None,
        "signal_quality": "bad", "description": "Запись отбракована", "model_version": "mock-v1",
    })
    r = TestClient(main.app).post("/api/check", json={"vehicle_id": "H142OX78", "session_id": "S-0113"})
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == "fixed"
    assert "запис" in body["text"].lower()
    assert "исправ" not in body["text"].lower()


def test_warning_quality_is_flagged_doubtful(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    seen = {}

    def fake_chat(messages, box):
        seen["prompt"] = messages[0]["content"]
        return "Результат сомнительный"

    monkeypatch.setattr(runtime, "chat", fake_chat)
    monkeypatch.setattr(clients, "diagnose", lambda v, s: {
        "vehicle_id": v, "session_id": s, "status": "anomaly", "anomaly_type": "F04",
        "anomaly_title": "Стук", "anomaly_score": 0.64, "confidence": 0.66,
        "signal_quality": "warning", "description": "шум", "model_version": "mock-v1",
    })
    r = TestClient(main.app).post("/api/check", json={"vehicle_id": "M739BA198", "session_id": "S-0103"})
    assert r.status_code == 200
    assert r.json()["doubtful"] is True
    assert "сомнительн" in seen["prompt"]


def test_ticket_is_sent_only_by_endpoint(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    sent = {}
    monkeypatch.setattr(clients, "create_ticket",
                        lambda p: sent.update(p) or {"ticket_id": "TKT-0007", "status": "created"})
    store.save_draft("T792HO98", "S-0043", {
        "vehicle_id": "T792HO98", "session_id": "S-0043", "anomaly_type": "F02",
        "conclusion": "Низкое давление масла", "urgency": "high",
        "operations": ["Проверить датчик"], "spare_parts": [],
        "references": [{"manual": "236-3902150-Б РЭ", "pdf_page": 27}],
    })
    r = TestClient(main.app).post("/api/tickets", json={"vehicle_id": "T792HO98", "session_id": "S-0043"})
    assert r.status_code == 200
    assert r.json()["ticket_id"] == "TKT-0007"
    assert sent["urgency"] == "high"


def test_ticket_without_draft_is_404(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    r = TestClient(main.app).post("/api/tickets", json={"vehicle_id": "T792HO98", "session_id": "S-0043"})
    assert r.status_code == 404


def test_check_rejects_unknown_vehicle(monkeypatch):
    def not_found(v, s):
        raise LookupError("vehicle_id not found")

    monkeypatch.setattr(clients, "diagnose", not_found)
    r = TestClient(main.app).post("/api/check", json={"vehicle_id": "NOPE", "session_id": "S-0001"})
    assert r.status_code == 404


def test_draft_from_check_reaches_the_ticket_endpoint(monkeypatch, tmp_path):
    """Полный путь: поиск → черновик в ответе → кнопка → ТОиР. Корпус синтетический."""
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(clients, "diagnose", lambda v, s: {
        "vehicle_id": v, "session_id": s, "status": "anomaly", "anomaly_type": "F02",
        "anomaly_title": "Низкое давление масла", "anomaly_score": 0.85, "confidence": 0.91,
        "signal_quality": "good", "description": "стук", "model_version": "mock-v1",
    })
    pages = PageIndex([{"manual": "236-3902150-Б РЭ", "page": 27,
                        "text": "При низком давлении масла проверьте датчик давления и маслоприёмник."}])
    monkeypatch.setattr(main, "INDEX", pages)

    def fake_chat(messages, box):
        box.call("search_manual", {"query": "низкое давление масла"})
        box.call("create_ticket", {
            "conclusion": "Низкое давление масла",
            "operations": ["Проверить датчик давления"],
            "spare_parts": [],
            "references": [{"manual": "236-3902150-Б РЭ", "pdf_page": 27}],
        })
        return "см. с. 27"

    monkeypatch.setattr(runtime, "chat", fake_chat)
    sent = {}
    monkeypatch.setattr(clients, "create_ticket",
                        lambda p: sent.update(p) or {"ticket_id": "TKT-0042"})
    client = TestClient(main.app)

    checked = client.post("/api/check", json={"vehicle_id": "T792HO98", "session_id": "S-0043"})
    assert checked.status_code == 200
    draft = checked.json()["draft"]
    assert draft["urgency"] == "high"
    assert draft["anomaly_type"] == "F02"

    ticket = client.post("/api/tickets", json={"vehicle_id": "T792HO98", "session_id": "S-0043"})
    assert ticket.status_code == 200
    assert ticket.json()["ticket_id"] == "TKT-0042"
    assert sent["references"] == [{"manual": "236-3902150-Б РЭ", "pdf_page": 27}]
