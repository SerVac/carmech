"""Opt-in HTTP flow using a live Base and local ML/ТОиР mocks."""

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import clients, main, runtime, store


pytestmark = pytest.mark.skipif(
    os.environ.get("CARMECH_LIVE_MOCKS") != "1",
    reason="set CARMECH_LIVE_MOCKS=1 to send one confirmed ticket to the mock",
)


def test_fixed_answers_and_confirmed_ticket(monkeypatch, tmp_path):
    catalog = Path(__file__).resolve().parents[2] / "base/kb/data/acceptance_queries.json"
    case = next(c for c in json.loads(catalog.read_text(encoding="utf-8"))["cases"]
                if c["case_id"] == "yamz236_valve_clearance")
    mock = case["mock_case"]
    anomaly = {key: mock[key] for key in ("vehicle_id", "session_id")}
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "live-mocks.db")
    sent = []
    create_ticket = clients.create_ticket

    def track_ticket(payload):
        sent.append(payload)
        return create_ticket(payload)

    monkeypatch.setattr(clients, "create_ticket", track_ticket)
    calls = []

    def simulated_chat(messages, box):
        calls.append(box.vehicle_id)
        passage = case["verified_excerpt"].split(" ", 1)[1]
        found = box.call("search_manual", {"query": passage})
        assert "error" not in found, found
        matches = [p for p in found["pages"] if p["manual"] == mock["operation_manual"]
                   and p["pdf_page"] == mock["operation_pdf_page"]]
        assert matches, found
        page = matches[0]
        reference = {key: page[key] for key in ("evidence_id", "manual", "pdf_page")}
        reference.update(engine_model=case["engine_model"], text=passage)
        quote = box.call("mechanic_kb_quote", reference)
        assert quote["quote_supported"] is True, quote
        draft = box.call("create_ticket", {
            "conclusion": mock["description"],
            "operations": [mock["candidate_operation"]],
            "references": [reference],
        })
        assert draft["status"] == "pending_confirmation", draft
        return "Сформирован черновик заявки."

    monkeypatch.setattr(runtime, "chat", simulated_chat)
    with TestClient(main.app) as client:
        for vehicle, session, expected in [
            ("H142OX78", "S-0113", main.FIXED_REPEAT),
            ("P456AT178", "S-0001", main.FIXED_NORMAL),
        ]:
            fixed = client.post("/api/check", json={"vehicle_id": vehicle, "session_id": session})
            assert fixed.status_code == 200, fixed.text
            assert fixed.json()["text"] == expected
        assert not calls

        check = client.post("/api/check", json=anomaly)
        assert check.status_code == 200, check.text
        assert check.json()["draft"]
        assert calls == [anomaly["vehicle_id"]]
        assert not sent

        ticket = client.post("/api/tickets", json=anomaly)
        assert ticket.status_code == 200, ticket.text
        assert ticket.json()["ticket_id"]
        assert len(sent) == 1
        assert {key: sent[0][key] for key in anomaly} == anomaly
        assert sent[0]["operations"] == [mock["candidate_operation"]]
        assert sent[0]["references"] == [{
            "manual": mock["operation_manual"], "pdf_page": mock["operation_pdf_page"],
        }]
