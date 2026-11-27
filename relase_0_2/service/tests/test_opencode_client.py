import threading

import httpx
import pytest

from app import gate, opencode_client, tools


def make_box(vehicle="T792HO98", check="S-0043"):
    box = tools.Toolbox(vehicle, check,
                        gate.route_diagnosis({"status": "anomaly", "signal_quality": "good"}))
    box.result = {"anomaly_type": "F02"}
    return box


class FakeServer:
    """Локальный HTTP-мок с историей и ответами на каждый отправленный промпт."""

    def __init__(self, lose_first=False):
        self.calls = []
        self.sessions = {}
        self.prompt_no = 0
        self.lose_first = lose_first
        self.lock = threading.Lock()

    def __call__(self, **kwargs):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def post(self, url, json=None):
        self.calls.append(("POST", url, json))
        if url == "/api/session":
            self.sessions[json["id"]] = []
            return httpx.Response(200, json={"data": {"id": json["id"]}})
        if url.endswith("/prompt"):
            sid = url.split("/")[3]
            if self.lose_first:
                self.lose_first = False
                return httpx.Response(404, json={"message": "Session not found"})
            with self.lock:
                self.prompt_no += 1
                n = self.prompt_no
                self.sessions[sid].insert(0, {"id": f"assistant-{n}", "type": "assistant",
                    "content": [{"type": "text", "text": f"Ответ {n}"}]})
            return httpx.Response(200, json={})
        if url.endswith("/wait"):
            return httpx.Response(204)
        return httpx.Response(200, json={})

    def get(self, url):
        self.calls.append(("GET", url, None))
        sid = url.split("/")[3]
        return httpx.Response(200, json={"data": self.sessions.get(sid, [])})

    def count(self, url):
        return sum(1 for method, path, _ in self.calls if method == "POST" and path == url)


@pytest.fixture
def setup(monkeypatch):
    srv = FakeServer()
    monkeypatch.setattr(opencode_client, "OPENCODE_PASSWORD", "test-password")
    monkeypatch.setattr(opencode_client, "POLL_INTERVAL", 0)
    monkeypatch.setattr(opencode_client.httpx, "Client", lambda **kw: srv)
    ids = iter(["session-1", "session-2", "session-3"])
    sessions = {}
    active = {}
    request_keys = {}
    bound_boxes = {}

    def bind(sid, vehicle, check, result=None, *, box=None, prompt_id=None, request_key=None):
        sessions[(vehicle, check)] = sid
        active[sid] = (True, prompt_id)
        request_keys[sid] = request_key
        bound_boxes[sid] = box

    monkeypatch.setattr(opencode_client.store, "new_session_id", lambda: next(ids))
    monkeypatch.setattr(opencode_client.store, "opencode_session", lambda v, c: sessions.get((v, c)))
    monkeypatch.setattr(opencode_client.store, "active_prompt", lambda sid: active.get(sid, (False, None)))
    monkeypatch.setattr(opencode_client.store, "active_request", lambda sid: request_keys.get(sid))
    monkeypatch.setattr(opencode_client.store, "toolbox_for", lambda sid: bound_boxes.get(sid))
    monkeypatch.setattr(opencode_client.store, "bind_session", bind)
    monkeypatch.setattr(opencode_client.store, "finish_turn", lambda sid: active.__setitem__(sid, (False, None)))
    monkeypatch.setattr(opencode_client.store, "unbind_session",
                        lambda sid: [sessions.pop(k, None) for k, v in list(sessions.items()) if v == sid])
    monkeypatch.setattr(opencode_client.store, "log_call", lambda *a, **k: None)
    return srv, sessions, active


def ask(text, box=None):
    return opencode_client.chat([{"role": "user", "content": text}], box or make_box())


def test_three_turns_reuse_session_and_return_each_new_answer(setup):
    server, _, _ = setup
    assert ask("проверка") == "Ответ 1"
    assert ask("уточнение 1") == "Ответ 2"
    assert ask("уточнение 2") == "Ответ 3"
    assert server.count("/api/session") == 1
    assert server.count("/api/session/session-1/prompt") == 3


def test_different_vehicles_get_separate_sessions(setup):
    server, _, _ = setup
    assert ask("вопрос", make_box("P456AT178", "S-0001")) == "Ответ 1"
    assert ask("вопрос", make_box("M333YK47", "S-0004")) == "Ответ 2"
    assert server.count("/api/session") == 2


def test_lost_existing_session_is_recreated_once(monkeypatch, setup):
    server, _, _ = setup
    server.lose_first = True
    monkeypatch.setattr(opencode_client.store, "new_session_id", iter(["lost", "recovered"]).__next__)
    assert ask("вопрос") == "Ответ 1"
    assert server.count("/api/session") == 2
    assert server.count("/api/session/lost/prompt") == 1


def test_no_password_fails_before_http(monkeypatch, setup):
    server, _, _ = setup
    monkeypatch.setattr(opencode_client, "OPENCODE_PASSWORD", "")
    with pytest.raises(RuntimeError, match="OPENCODE_PASSWORD"):
        ask("вопрос")
    assert server.calls == []


def test_response_selection_skips_tool_interim_and_stale_messages():
    messages = [
        {"id": "interim", "type": "assistant", "finish": "tool-calls",
         "content": [{"type": "text", "text": "Промежуточный текст"},
                     {"type": "tool", "name": "mechanic_kb_search"}]},
        {"id": "answer", "type": "assistant",
         "content": [{"type": "text", "text": "Новый ответ"}]},
        {"id": "before-turn", "type": "assistant",
         "content": [{"type": "text", "text": "Старый ответ"}]},
    ]
    assert opencode_client._assistant_text(messages, "before-turn") == "Новый ответ"

def test_same_text_in_two_turns_with_unidentified_messages():
    response = {"type": "assistant", "content": [{"type": "text", "text": "Same response"}]}
    old = [response]
    current = [response, *old]
    boundary = opencode_client._history_boundary(old)
    assert opencode_client._assistant_text(old, boundary) == ""
    assert opencode_client._assistant_text(current, boundary) == "Same response"
