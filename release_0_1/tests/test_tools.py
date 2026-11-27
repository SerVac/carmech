import pytest

from app import gate, tools
from app.kb.index import PageIndex

PAGES = [{"manual": "236-3902150-Б РЭ", "page": 27,
          "text": "При низком давлении масла проверьте датчик давления и маслоприёмник."}]


@pytest.fixture
def box(monkeypatch):
    b = tools.Toolbox("T792HO98", "S-0043",
                      gate.route_diagnosis({"status": "anomaly", "signal_quality": "good"}))
    b.index = PageIndex(PAGES)
    b.result = {"anomaly_type": "F02", "anomaly_score": 0.85, "confidence": 0.8,
                "signal_quality": "good", "status": "anomaly"}
    return b


def test_schemas_only_contain_allowed_tools(box):
    names = [s["function"]["name"] for s in box.schemas()]
    assert names == ["search_manual", "create_ticket"]


def test_search_injects_engine_and_records_served(box):
    out = box.call("search_manual", {"query": "низкое давление масла"})
    assert out["pages"][0]["page"] == 27
    assert ("236-3902150-Б РЭ", 27) in box.served


def test_search_has_no_engine_argument(box):
    schema = next(s for s in box.schemas() if s["function"]["name"] == "search_manual")
    assert "engine_model" not in schema["function"]["parameters"]["properties"]


def test_search_budget_is_enforced(box):
    box.call("search_manual", {"query": "масло"})
    box.call("search_manual", {"query": "масло"})
    out = box.call("search_manual", {"query": "масло"})
    assert out["error"] == "budget_exhausted"


def test_ticket_draft_is_not_sent(box, monkeypatch):
    sent = []
    monkeypatch.setattr(tools.clients, "create_ticket", lambda p: sent.append(p) or {"ticket_id": "X"})
    box.call("search_manual", {"query": "низкое давление масла"})
    out = box.call("create_ticket", {
        "conclusion": "Низкое давление масла",
        "operations": ["Проверить датчик давления"],
        "spare_parts": [],
        "references": [{"manual": "236-3902150-Б РЭ", "pdf_page": 27}],
    })
    assert out["status"] == "pending_confirmation"
    assert sent == []


def test_ticket_with_unserved_page_is_refused(box):
    out = box.call("create_ticket", {
        "conclusion": "x", "operations": ["y"], "spare_parts": [],
        "references": [{"manual": "236-3902150-Б РЭ", "pdf_page": 999}],
    })
    assert out["status"] == "rejected"
    assert any("не выдавалась" in p for p in out["problems"])


def test_ticket_urgency_comes_from_code(box):
    box.call("search_manual", {"query": "низкое давление масла"})
    out = box.call("create_ticket", {
        "conclusion": "x", "operations": ["y"], "spare_parts": [],
        "references": [{"manual": "236-3902150-Б РЭ", "pdf_page": 27}],
        "urgency": "low",
    })
    assert out["draft"]["urgency"] == "high"


def test_tool_outside_gate_is_refused(box):
    assert box.call("get_diagnosis", {"vehicle_id": "X", "session_id": "S"}) == {"error": "not_allowed"}
