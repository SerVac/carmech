import json

from app import gate
from app.config import DATA


def test_check_failed_blocks_everything():
    g = gate.route_diagnosis({"status": "check_failed", "signal_quality": "bad"})
    assert g.mode == gate.MODE_FIXED
    assert g.allowed == ()
    assert g.steps == 0
    assert g.searches == 0


def test_bad_quality_with_anomaly_still_blocks():
    g = gate.route_diagnosis({"status": "anomaly", "signal_quality": "bad"})
    assert g.allowed == ()


def test_normal_blocks_everything():
    g = gate.route_diagnosis({"status": "normal", "signal_quality": "good"})
    assert g.mode == gate.MODE_FIXED
    assert g.allowed == ()


def test_anomaly_allows_search_and_ticket_but_not_diagnosis():
    g = gate.route_diagnosis({"status": "anomaly", "signal_quality": "good"})
    assert g.mode == gate.MODE_ANOMALY
    assert g.allowed == ("search_manual", "mechanic_kb_quote", "create_ticket")
    assert g.searches == 2
    assert 1 <= g.steps <= 4


def test_chat_after_check_failed_has_no_search():
    assert gate.route_chat({"status": "check_failed", "signal_quality": "bad"}).allowed == ()


def test_chat_without_result_can_ask():
    g = gate.route_chat(None)
    assert g.mode == gate.MODE_ASK
    assert "search_manual" in g.allowed


def test_gate_on_every_mock_session():
    data = json.loads((DATA / "vehicles.json").read_text(encoding="utf-8"))
    for v in data["vehicles"]:
        for s in v["sessions"]:
            g = gate.route_diagnosis(s)
            if s["status"] in ("normal", "check_failed") or s["signal_quality"] == "bad":
                assert g.allowed == (), (v["vehicle_id"], s["session_id"])
            else:
                assert g.allowed == ("search_manual", "mechanic_kb_quote", "create_ticket")
