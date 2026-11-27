import json

from app import scoring
from app.config import DATA


def test_high_needs_risk_code_and_score():
    assert scoring.urgency({"anomaly_type": "F02", "anomaly_score": 0.85}) == "high"
    assert scoring.urgency({"anomaly_type": "F02", "anomaly_score": 0.70}) == "medium"
    assert scoring.urgency({"anomaly_type": "F11", "anomaly_score": 0.95}) == "medium"


def test_low_below_sixty():
    assert scoring.urgency({"anomaly_type": "F04", "anomaly_score": 0.58}) == "low"


def test_every_anomaly_gets_a_value():
    data = json.loads((DATA / "vehicles.json").read_text(encoding="utf-8"))
    seen = set()
    for v in data["vehicles"]:
        for s in v["sessions"]:
            if s["status"] == "anomaly":
                seen.add(scoring.urgency(s))
    assert seen == {"low", "medium", "high"}
