import threading
import time

import httpx
import pytest

from app import gate, opencode_client, settings, store, tools


DEAD_TURN = {"id": "dead-1", "type": "assistant",
             "model": {"providerID": "opencode", "id": "iceman-free"},
             "finish": "error", "content": [],
             "error": {"type": "provider.free-limit", "status": 429,
                       "message": "Free usage limit reached. Retry in 18h.",
                       "retryAfterMs": 66007000}}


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
        self.created = []
        self.selection = None
        self.applied = {}
        self.catalog = [
            {"id": "haiku", "providerID": "302ai", "name": "Haiku", "capabilities": {"tools": True}},
            {"id": "plain", "providerID": "302ai", "name": "Plain", "capabilities": {"tools": False}},
            # /api/model отдаёт и бесплатные модели самого OpenCode.
            {"id": "free", "providerID": "opencode", "name": "Free",
             "capabilities": {"tools": True}},
        ]
        self.model_params = None
        self.switch_status = 204
        self.prompt_no = 0
        self.prompt_status = 200  # ответ на промпт: 5xx вместо хода
        self.lose_first = lose_first
        self.error = None        # ответ на промпт: ошибка провайдера вместо текста
        self.silent = False      # промпт не даёт ни текста, ни ошибки: ход висит
        self.model_sets = []     # все записи модели сессии через store.set_session_model
        self.binds = []          # модель, с которой ушёл каждый POST /prompt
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
            self.created.append(json)
            self.sessions[json["id"]] = []
            return httpx.Response(200, json={"data": {"id": json["id"]}})
        if url.endswith("/prompt"):
            sid = url.split("/")[3]
            if self.lose_first:
                self.lose_first = False
                return httpx.Response(404, json={"message": "Session not found"})
            if self.prompt_status >= 400:
                return httpx.Response(self.prompt_status, json={"message": "server error"})
            if self.silent:
                return httpx.Response(200, json={})
            with self.lock:
                self.prompt_no += 1
                n = self.prompt_no
                if self.error:
                    self.sessions[sid].insert(0, {"id": f"assistant-{n}", "type": "assistant",
                        "finish": "error", "error": self.error, "content": []})
                else:
                    self.sessions[sid].insert(0, {"id": f"assistant-{n}", "type": "assistant",
                        "content": [{"type": "text", "text": f"Ответ {n}"}]})
            return httpx.Response(200, json={})
        if url.endswith("/model"):
            return httpx.Response(self.switch_status)
        if url.endswith("/wait"):
            return httpx.Response(204)
        return httpx.Response(200, json={})

    def get(self, url, params=None):
        self.calls.append(("GET", url, params))
        if url == "/api/model":
            self.model_params = params
            return httpx.Response(200, json={"data": self.catalog})
        sid = url.split("/")[3]
        return httpx.Response(200, json={"data": self.sessions.get(sid, [])})

    def count(self, url):
        return sum(1 for method, path, _ in self.calls if method == "POST" and path == url)

    def switches(self):
        return [body for method, path, body in self.calls
                if method == "POST" and path.endswith("/model")]

    def paths(self):
        return [path for _, path, _ in self.calls]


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

    def bind(sid, vehicle, check, result=None, *, box=None, prompt_id=None, request_key=None,
             model=None):
        sessions[(vehicle, check)] = sid
        active[sid] = (True, prompt_id)
        request_keys[sid] = request_key
        bound_boxes[sid] = box
        srv.binds.append(model)
        if model:
            srv.applied[sid] = model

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
    monkeypatch.setattr(opencode_client.settings, "get_selection", lambda role="mechanic": srv.selection)
    monkeypatch.setattr(opencode_client.store, "session_model", lambda sid: srv.applied.get(sid))

    def set_session_model(sid, provider, model):
        srv.applied[sid] = (provider, model)
        srv.model_sets.append((sid, provider, model))

    monkeypatch.setattr(opencode_client.store, "set_session_model", set_session_model)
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


def test_assistant_error_sees_nested_error_and_error_finish():
    nested = {"type": "assistant", "content": [],
              "info": {"role": "assistant", "error": {"type": "provider.free-limit", "status": 429}}}
    assert opencode_client._assistant_error([nested]) == {"type": "provider.free-limit", "status": 429}
    stalled = [{"id": "e", "type": "assistant", "finish": "error", "content": []}]
    assert opencode_client._assistant_error(stalled) == {}
    assert opencode_client._assistant_error(stalled, "missing") is None  # граница потеряна
    ok = [{"type": "assistant", "content": [{"type": "text", "text": "ok"}]}]
    assert opencode_client._assistant_error(ok) is None


def test_selected_model_is_sent_on_session_create(setup):
    server, _, _ = setup
    server.selection = ("ai302", "haiku")
    assert ask("проверка") == "Ответ 1"
    assert server.created == [{"id": "session-1", "agent": "mechanic",
                               "location": {"directory": "/workspace"},
                               "model": {"providerID": "ai302", "id": "haiku"}}]
    assert server.applied["session-1"] == ("ai302", "haiku")
    assert server.switches() == []


def test_no_selection_sends_no_model_and_no_switch(setup):
    server, _, _ = setup
    assert ask("проверка") == "Ответ 1"
    assert ask("уточнение") == "Ответ 2"
    assert "model" not in server.created[0]
    assert server.switches() == []
    assert server.applied == {}


def test_same_model_is_not_switched_again(setup):
    server, _, _ = setup
    server.selection = ("ai302", "haiku")
    assert ask("проверка") == "Ответ 1"
    assert ask("уточнение") == "Ответ 2"
    assert server.count("/api/session") == 1
    assert server.switches() == []


def test_changed_selection_switches_once_before_new_prompt(setup):
    server, _, _ = setup
    server.selection = ("ai302", "haiku")
    assert ask("проверка") == "Ответ 1"
    server.selection = ("ai302", "plain")
    assert ask("уточнение") == "Ответ 2"
    assert server.switches() == [{"model": {"providerID": "ai302", "id": "plain"}}]
    assert server.applied["session-1"] == ("ai302", "plain")
    paths = server.paths()
    switch = paths.index("/api/session/session-1/model")
    assert switch < paths.index("/api/session/session-1/prompt", switch)


def test_switch_waits_for_active_turn(setup):
    server, sessions, active = setup
    server.selection = ("ai302", "haiku")
    assert ask("проверка") == "Ответ 1"
    server.selection = ("ai302", "plain")
    # Прошлый ход завершился тайм-аутом на стороне web: сессия занята.
    sessions[("T792HO98", "S-0043")] = "session-1"
    active["session-1"] = (True, "count:0")
    assert ask("уточнение") == "Ответ 2"
    paths = server.paths()
    switch = paths.index("/api/session/session-1/model")
    assert switch > paths.index("/api/experimental/session/session-1/wait")
    assert switch < max(i for i, path in enumerate(paths) if path == "/api/session/session-1/prompt")


def test_list_models_returns_flat_catalog_and_skips_broken_entries(setup):
    server, _, _ = setup
    server.catalog.append({"id": "no-provider", "name": "Сирота"})
    assert opencode_client.list_models() == [
        {"provider_id": "302ai", "id": "haiku", "name": "Haiku", "tools": True},
        {"provider_id": "302ai", "id": "plain", "name": "Plain", "tools": False},
    ]
    assert server.model_params == {"types": "chat", "location[directory]": "/workspace"}


def test_list_models_keeps_only_our_providers(setup):
    server, _, _ = setup
    assert [m["provider_id"] for m in opencode_client.list_models()] == ["302ai", "302ai"]


def test_list_models_without_provider_filter_returns_everything(setup, monkeypatch):
    server, _, _ = setup
    monkeypatch.setattr(opencode_client, "MODEL_PROVIDERS", ())
    assert [m["provider_id"] for m in opencode_client.list_models()] == [
        "302ai", "302ai", "opencode"]


def test_list_models_without_our_provider_is_empty_not_error(setup):
    server, _, _ = setup
    server.catalog = [{"id": "free", "providerID": "opencode", "name": "Free"}]
    assert opencode_client.list_models() == []


def test_list_models_without_password_fails_before_http(monkeypatch, setup):
    server, _, _ = setup
    monkeypatch.setattr(opencode_client, "OPENCODE_PASSWORD", "")
    with pytest.raises(RuntimeError, match="OPENCODE_PASSWORD"):
        opencode_client.list_models()
    assert server.calls == []


@pytest.fixture
def real_store(monkeypatch, tmp_path):
    """Настоящий SQLite и настоящие store-функции: проверяют порядок bind и записи модели."""
    srv = FakeServer()
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(opencode_client, "OPENCODE_PASSWORD", "test-password")
    monkeypatch.setattr(opencode_client, "POLL_INTERVAL", 0)
    monkeypatch.setattr(opencode_client.httpx, "Client", lambda **kw: srv)
    monkeypatch.setattr(opencode_client.settings, "get_selection", lambda role="mechanic": srv.selection)
    return srv


def test_created_session_persists_selected_model_in_sqlite(real_store):
    server = real_store
    server.selection = ("ai302", "haiku")
    assert ask("первый вопрос") == "Ответ 1"
    ses_id = store.opencode_session("T792HO98", "S-0043")
    assert store.session_model(ses_id) == ("ai302", "haiku")
    assert ask("второй вопрос") == "Ответ 2"
    assert server.switches() == []


def test_switch_404_keeps_dialog_on_current_model(real_store):
    server = real_store
    server.selection = ("ai302", "haiku")
    assert ask("первый вопрос") == "Ответ 1"
    first_id = store.opencode_session("T792HO98", "S-0043")
    server.selection = ("ai302", "plain")
    server.switch_status = 404
    assert ask("второй вопрос") == "Ответ 2"
    assert server.count("/api/session") == 1  # 404 на switch не повод рвать диалог
    assert store.opencode_session("T792HO98", "S-0043") == first_id
    assert store.session_model(first_id) == ("ai302", "haiku")
    failed = [call for call in store.calls("S-0043") if call["tool"] == "model_switch_failed"]
    assert first_id in failed[0]["args"] and '"status": 404' in failed[0]["args"]
    assert failed[0]["ok"] is False


def test_settings_unavailable_does_not_break_chat(real_store, monkeypatch):
    server = real_store

    def down(role="mechanic"):
        raise settings.SettingsError("down")

    monkeypatch.setattr(opencode_client.settings, "get_selection", down)
    assert ask("вопрос") == "Ответ 1"
    assert server.created and "model" not in server.created[0]


def test_failed_switch_keeps_dialog_on_current_model(real_store):
    server = real_store
    server.selection = ("ai302", "haiku")
    assert ask("первый вопрос") == "Ответ 1"
    server.selection = ("ai302", "plain")
    server.switch_status = 500
    assert ask("второй вопрос") == "Ответ 2"
    ses_id = store.opencode_session("T792HO98", "S-0043")
    assert store.session_model(ses_id) == ("ai302", "haiku")
    failed = [call for call in store.calls("S-0043") if call["tool"] == "model_switch_failed"]
    assert ses_id in failed[0]["args"] and '"status": 500' in failed[0]["args"]
    assert failed[0]["ok"] is False


def test_reset_switches_session_back_to_default_model(real_store, monkeypatch):
    server = real_store
    server.selection = ("302ai", "free")
    assert ask("первый вопрос") == "Ответ 1"
    ses_id = store.opencode_session("T792HO98", "S-0043")
    assert store.session_model(ses_id) == ("302ai", "free")

    monkeypatch.setattr(opencode_client.settings, "get_selection", lambda role="mechanic": None)
    monkeypatch.setattr(opencode_client, "OPENCODE_DEFAULT_MODEL", "302ai/haiku")
    assert ask("второй вопрос") == "Ответ 2"
    assert server.switches() == [{"model": {"providerID": "302ai", "id": "haiku"}}]
    assert store.session_model(ses_id) == ("302ai", "haiku")


def test_dead_active_turn_fails_fast_and_clears_it(setup, monkeypatch):
    server, sessions, active = setup
    sessions[("T792HO98", "S-0043")] = "session-1"
    server.sessions["session-1"] = [dict(DEAD_TURN)]
    active["session-1"] = (True, None)
    server.selection = ("302ai", "haiku")
    server.error = DEAD_TURN["error"]
    monkeypatch.setattr(opencode_client, "OPENCODE_DEFAULT_MODEL", "302ai/haiku")
    monkeypatch.setattr(opencode_client, "POLL_INTERVAL", 0.01)

    started = time.monotonic()
    with pytest.raises(RuntimeError, match="provider.free-limit 429"):
        ask("проверка")
    assert time.monotonic() - started < 10
    polls = sum(1 for method, path, _ in server.calls
                if method == "GET" and path == "/api/session/session-1/message")
    assert polls < 10  # мёртвый ход не крутит опрос до OPENCODE_TIMEOUT
    assert active["session-1"] == (False, None)


def test_dead_active_turn_does_not_block_new_question(setup, monkeypatch):
    server, sessions, active = setup
    sessions[("T792HO98", "S-0043")] = "session-1"
    server.sessions["session-1"] = [dict(DEAD_TURN)]
    active["session-1"] = (True, None)
    monkeypatch.setattr(opencode_client, "POLL_INTERVAL", 0.01)

    assert ask("новый вопрос") == "Ответ 1"
    assert server.count("/api/session/session-1/prompt") == 1
    assert active["session-1"] == (False, None)


def test_failed_selected_model_retries_once_on_default_model(setup, monkeypatch):
    server, _, _ = setup
    server.selection = ("opencode", "iceman-free")
    server.error = DEAD_TURN["error"]
    monkeypatch.setattr(opencode_client, "OPENCODE_DEFAULT_MODEL", "302ai/claude-haiku-5-5")

    with pytest.raises(RuntimeError, match="302ai/claude-haiku-5-5.*provider.free-limit 429"):
        ask("проверка")
    assert ("session-1", "302ai", "claude-haiku-5-5") in server.model_sets
    assert server.count("/api/session/session-1/prompt") == 2
    # Второй промпт идёт без выбора модели: мёртвую selected не передаём, в сессии
    # остаётся записанная модель по умолчанию.
    assert server.binds == [("opencode", "iceman-free"), None]


def test_lost_boundary_is_detected_without_waiting(real_store):
    server = real_store
    server.sessions["session-9"] = []  # границы "gone" в истории сервера нет
    store.bind_session("session-9", "T792HO98", "S-0043",
                       {"status": "anomaly", "signal_quality": "good"},
                       prompt_id="gone", request_key="old")

    # Дочитать такой ход нельзя: ждать OPENCODE_TIMEOUT незачем, ход снимается сразу.
    started = time.monotonic()
    assert ask("новый вопрос") == "Ответ 1"
    assert time.monotonic() - started < 10
    assert store.active_prompt("session-9") == (False, None)
    assert server.count("/api/session/session-9/prompt") == 1
    failed = [call for call in store.calls("S-0043") if call["tool"] == "turn_failed"]
    assert '"type": "stale_boundary"' in failed[0]["args"] and failed[0]["ok"] is False


def test_prompt_5xx_does_not_leave_the_turn_active(setup):
    server, _, active = setup
    server.prompt_status = 500

    # Перезапуск контейнера opencode: ответа не будет, ход снимаем сразу.
    with pytest.raises(RuntimeError, match="OpenCode ответил 500"):
        ask("проверка")
    assert active["session-1"] == (False, None)
    assert server.count("/api/session/session-1/prompt") == 1


def test_plain_timeout_keeps_active_turn(real_store, monkeypatch):
    server = real_store
    server.silent = True  # ни текста, ни ошибки: только тайм-аут
    monkeypatch.setattr(opencode_client, "OPENCODE_TIMEOUT", 0.2)
    monkeypatch.setattr(opencode_client, "POLL_INTERVAL", 0.01)

    # Живой, но медленный ход не снимаем: следующий запрос дочитает его.
    with pytest.raises(RuntimeError, match="не вернул ответ"):
        ask("проверка")
    assert store.active_prompt(store.opencode_session("T792HO98", "S-0043"))[0]
