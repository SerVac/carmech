import httpx
import pytest

from app import clients


def transport(handler):
    return httpx.MockTransport(handler)


def test_diagnose_returns_body(monkeypatch):
    body = {"status": "anomaly", "anomaly_type": "F02", "anomaly_score": 0.85,
            "confidence": 0.91, "signal_quality": "good", "anomaly_title": "Низкое давление масла"}

    def handler(request):
        assert request.url.path == "/diagnose"
        assert b"M333YK47" in request.content
        return httpx.Response(200, json=body)

    monkeypatch.setattr(clients, "_transport", transport(handler))
    assert clients.diagnose("M333YK47", "S-0005") == body


def test_diagnose_404_raises_lookup(monkeypatch):
    monkeypatch.setattr(clients, "_transport", transport(lambda r: httpx.Response(404, json={"detail": "nope"})))
    with pytest.raises(LookupError):
        clients.diagnose("NOPE", "S-0005")


def test_ticket_422_raises_value_error(monkeypatch):
    monkeypatch.setattr(clients, "_transport", transport(lambda r: httpx.Response(422, json={"detail": []})))
    with pytest.raises(ValueError):
        clients.create_ticket({})
