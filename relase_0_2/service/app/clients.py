"""HTTP-клиенты мок-ML и мок-ТОиР."""

import httpx

from .config import ML_URL, TOIR_URL

_transport: httpx.BaseTransport | None = None


def _client() -> httpx.Client:
    return httpx.Client(timeout=20, transport=_transport)


def diagnose(vehicle_id: str, session_id: str) -> dict:
    with _client() as c:
        r = c.post(f"{ML_URL}/diagnose", json={"vehicle_id": vehicle_id, "session_id": session_id})
    if r.status_code == 404:
        raise LookupError(r.text)
    r.raise_for_status()
    return r.json()


def create_ticket(payload: dict) -> dict:
    with _client() as c:
        r = c.post(f"{TOIR_URL}/tickets", json=payload)
    if r.status_code == 404:
        raise LookupError(r.text)
    if r.status_code == 422:
        raise ValueError(r.text)
    r.raise_for_status()
    return r.json()
