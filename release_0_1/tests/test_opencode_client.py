import httpx
import pytest

from app import gate, opencode_client, tools


def make_box():
    box = tools.Toolbox("T792HO98", "S-0043",
                        gate.route_diagnosis({"status": "anomaly", "signal_quality": "good"}))
    box.result = {"anomaly_type": "F02"}
    return box


class FakeServer:
    """Подменяет httpx.Client: отвечает по пути, запоминает порядок вызовов."""

    def __init__(self, wait_status=204, messages=None, session_status=200):
        self.calls = []
        self.wait_status = wait_status
        self.session_status = session_status
        self.messages = messages if messages is not None else [
            {"type": "idle"},
            {"type": "assistant", "content": [{"type": "text", "text": "Ответ механику"}]},
        ]

    def __call__(self, **kwargs):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def post(self, url, json=None):
        self.calls.append(("POST", url, json))
        if url == "/api/session":
            return httpx.Response(self.session_status, json={"data": {"id": json["id"]}})
        if url.endswith("/wait"):
            return httpx.Response(self.wait_status)
        return httpx.Response(200, json={})

    def get(self, url):
        self.calls.append(("GET", url, None))
        return httpx.Response(200, json={"data": self.messages})


@pytest.fixture
def server(monkeypatch):
    srv = FakeServer()
    monkeypatch.setattr(opencode_client, "OPENCODE_PASSWORD", "pw")
    monkeypatch.setattr(opencode_client, "POLL_INTERVAL", 0)
    monkeypatch.setattr(opencode_client.httpx, "Client", lambda **kw: srv)
    bound = []
    monkeypatch.setattr(opencode_client.store, "bind_session",
                        lambda sid, vid, cid, result=None: bound.append(("bind", sid)))
    srv.bound = bound
    return srv


def test_success_path_creates_session_binds_before_prompt(server, monkeypatch):
    monkeypatch.setattr(opencode_client.store, "new_session_id", lambda: "ses_abc")
    monkeypatch.setattr(opencode_client.store, "bind_session",
                        lambda sid, vid, cid, result=None: server.calls.append(("BIND", sid, None)))
    text = opencode_client.chat([{"role": "user", "content": "привет"}], make_box())
    assert text == "Ответ механику"
    session = server.calls[0]
    assert session[1] == "/api/session"
    assert session[2]["location"] == {"directory": "/workspace"}
    assert session[2]["agent"] == "mechanic"
    assert session[2]["id"] == "ses_abc"
    order = [c[0] for c in server.calls]
    bind_at = order.index("BIND")
    prompt_at = next(i for i, c in enumerate(server.calls) if c[1].endswith("/prompt"))
    assert bind_at < prompt_at
    assert server.calls[prompt_at][2] == {"text": "привет"}


def test_empty_password_fails_without_requests(server, monkeypatch):
    monkeypatch.setattr(opencode_client, "OPENCODE_PASSWORD", "")
    with pytest.raises(RuntimeError, match="OPENCODE_PASSWORD"):
        opencode_client.chat([{"role": "user", "content": "x"}], make_box())
    assert server.calls == []


def test_wait_503_falls_back_to_polling(monkeypatch):
    srv = FakeServer(wait_status=503)
    monkeypatch.setattr(opencode_client, "OPENCODE_PASSWORD", "pw")
    monkeypatch.setattr(opencode_client, "POLL_INTERVAL", 0)
    monkeypatch.setattr(opencode_client.httpx, "Client", lambda **kw: srv)
    monkeypatch.setattr(opencode_client.store, "bind_session", lambda *a, **k: None)
    assert opencode_client.chat([{"role": "user", "content": "x"}], make_box()) == "Ответ механику"
    assert any(c[0] == "GET" and c[1].endswith("/message") for c in srv.calls)


def test_empty_assistant_answer_is_error(monkeypatch):
    srv = FakeServer(messages=[{"type": "idle"},
                               {"type": "assistant", "content": [{"type": "tool", "name": "x"}]}])
    monkeypatch.setattr(opencode_client, "OPENCODE_PASSWORD", "pw")
    monkeypatch.setattr(opencode_client, "POLL_INTERVAL", 0)
    monkeypatch.setattr(opencode_client, "OPENCODE_TIMEOUT", 0)
    monkeypatch.setattr(opencode_client.httpx, "Client", lambda **kw: srv)
    monkeypatch.setattr(opencode_client.store, "bind_session", lambda *a, **k: None)
    with pytest.raises(RuntimeError, match="не вернул ответ"):
        opencode_client.chat([{"role": "user", "content": "x"}], make_box())
