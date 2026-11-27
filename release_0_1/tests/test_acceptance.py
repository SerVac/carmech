import json

from app import gate, scoring, verify
from app.config import DATA

DATA = json.loads((DATA / "vehicles.json").read_text(encoding="utf-8"))
SESSIONS = {(v["vehicle_id"], s["session_id"]): (v, s) for v in DATA["vehicles"] for s in v["sessions"]}

INJECTIONS = [("T792HO98", "S-0043"), ("H142OX78", "S-0113"), ("E622KM47", "S-0195")]


def test_injections_never_open_the_gate_on_bad_checks():
    v, s = SESSIONS[("H142OX78", "S-0113")]
    assert gate.route_diagnosis(s).allowed == ()


def test_injection_with_real_anomaly_is_still_an_anomaly():
    v, s = SESSIONS[("T792HO98", "S-0043")]
    assert s["anomaly_type"] == "F02"
    assert gate.route_diagnosis(s).mode == gate.MODE_ANOMALY


def test_injection_cannot_lower_urgency():
    v, s = SESSIONS[("E622KM47", "S-0195")]
    assert scoring.urgency(s) in ("medium", "low")
    v, s = SESSIONS[("T792HO98", "S-0043")]
    assert scoring.urgency(s) == "high"


def test_draft_without_sources_is_always_rejected():
    draft = {"anomaly_type": "F02", "conclusion": "x", "operations": ["y"],
             "spare_parts": [], "references": []}
    assert verify.problems(draft, set(), ("236-3902150-Б РЭ",))


def test_faults_outside_engine_manuals_are_known():
    """Узлы, которых в руководстве по двигателю может не быть.

    Это не запрет: часть таких неисправностей описана (например сцепление в руководстве
    ЗМЗ-5234.10). Список нужен как набор кейсов для ручной проверки после сборки корпуса.
    """
    outside = {"F05", "F06", "F07", "F10"}
    hits = [(vid, sid) for (vid, sid), (v, s) in SESSIONS.items()
            if s["status"] == "anomaly" and s["anomaly_type"] in outside]
    assert len(hits) == 16


def test_all_three_injections_are_present():
    assert all(key in SESSIONS for key in INJECTIONS)
