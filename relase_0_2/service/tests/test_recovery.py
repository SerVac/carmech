import httpx
import pytest

from app import gate, opencode_client, store, tools


def make_box():
    box = tools.Toolbox("T792HO98", "S-0043",
                        gate.route_diagnosis({"status": "anomaly", "signal_quality": "good"}))
    box.result = {"anomaly_type": "F02", "anomaly_score": 0.85, "confidence": 0.8,
                  "signal_quality": "good", "status": "anomaly"}
    return box


class LostServer:
    """Первые `lose` промптов отвечают 404, дальше всё успешно."""

    def __init__(self, lose=0):
        self.lose = lose
        self.calls = []
        self.session_no = 0
        self.messages = {}

    def __call__(self, **kwargs):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def post(self, url, json=None):
        self.calls.append(("POST", url, json))
        if url == "/api/session":
            self.messages[json["id"]] = []
            return httpx.Response(200, json={"data": {"id": json["id"]}})
        if url.endswith("/prompt"):
            if self.lose > 0:
                self.lose -= 1
                return httpx.Response(404, json={"message": "Session not found"})
            self.session_no += 1
            self.messages[url.split("/")[3]].insert(0, {
                "id": f"assistant-{self.session_no}", "type": "assistant",
                "content": [{"type": "text", "text": "Ответ механику"}]})
            return httpx.Response(200, json={})
        if url.endswith("/wait"):
            return httpx.Response(204)
        return httpx.Response(200, json={})

    def get(self, url):
        self.calls.append(("GET", url, None))
        return httpx.Response(200, json={"data": self.messages.get(url.split("/")[3], [])})

    def count(self, suffix):
        return sum(1 for c in self.calls if c[0] == "POST" and str(c[1]).endswith(suffix))

    def session_ids(self):
        return [c[2]["id"] for c in self.calls if c[1] == "/api/session"]


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(opencode_client, "OPENCODE_PASSWORD", "pw")
    monkeypatch.setattr(opencode_client, "POLL_INTERVAL", 0)
    unbound = []
    real_unbind = store.unbind_session

    def spy_unbind(sid):
        unbound.append(sid)
        real_unbind(sid)

    monkeypatch.setattr(opencode_client.store, "unbind_session", spy_unbind)
    # Выбор модели живёт в Postgres: в этих тестах его нет.
    monkeypatch.setattr(opencode_client.settings, "get_selection", lambda role="mechanic": None)
    return unbound


def use(monkeypatch, srv):
    monkeypatch.setattr(opencode_client.httpx, "Client", lambda **kw: srv)
    return srv


def test_lost_session_is_retried_once(monkeypatch, env):
    srv = use(monkeypatch, LostServer(lose=1))
    text = opencode_client.chat([{"role": "user", "content": "x"}], make_box())
    assert text == "Ответ механику"
    ids = srv.session_ids()
    assert len(ids) == 2
    assert env == [ids[0]]
    assert [c["tool"] for c in store.calls("S-0043")] == ["session_lost"]
    assert srv.count("/prompt") == 2


def test_second_loss_raises_without_third_try(monkeypatch, env):
    srv = use(monkeypatch, LostServer(lose=2))
    with pytest.raises(RuntimeError, match="потерял сессию дважды"):
        opencode_client.chat([{"role": "user", "content": "x"}], make_box())
    assert srv.count("/prompt") == 2
    assert len(srv.session_ids()) == 2
    # обе мёртвые привязки сняты: в sessions не осталось строк
    assert store.opencode_session("T792HO98", "S-0043") is None


def test_success_first_try_has_no_recovery(monkeypatch, env):
    srv = use(monkeypatch, LostServer(lose=0))
    assert opencode_client.chat([{"role": "user", "content": "x"}], make_box()) == "Ответ механику"
    assert len(srv.session_ids()) == 1
    assert env == []
    assert store.calls("S-0043") == []
    assert store.opencode_session("T792HO98", "S-0043") == srv.session_ids()[0]


def test_lost_persisted_dialogue_is_reported(monkeypatch, env):
    srv = use(monkeypatch, LostServer())
    assert opencode_client.chat([{"role": "user", "content": "первый вопрос"}], make_box()) == "Ответ механику"
    srv.lose = 1
    answer = opencode_client.chat([{"role": "user", "content": "уточнение"}], make_box())
    assert answer == "Контекст предыдущего диалога потерян. Ответ механику"
    assert len(srv.session_ids()) == 2


def test_timeout_keeps_active_turn_and_next_call_drains_it(monkeypatch, env):
    class DelayedServer(LostServer):
        def __init__(self):
            super().__init__()
            self.release = False

        def post(self, url, json=None):
            self.calls.append(("POST", url, json))
            if url == "/api/session":
                self.messages[json["id"]] = []
                return httpx.Response(200, json={"data": {"id": json["id"]}})
            if url.endswith("/prompt"):
                if self.release:
                    self.session_no += 1
                    self.messages[url.split("/")[3]].insert(0, {
                        "id": f"assistant-{self.session_no}", "type": "assistant",
                        "content": [{"type": "text", "text": f"Ответ {self.session_no}"}]})
                return httpx.Response(200, json={})
            if url.endswith("/wait"):
                if self.release and not any(self.messages.values()):
                    self.session_no += 1
                    sid = url.split("/")[4]
                    self.messages[sid].insert(0, {
                        "id": f"assistant-{self.session_no}", "type": "assistant",
                        "content": [{"type": "text", "text": f"Ответ {self.session_no}"}]})
                return httpx.Response(204)
            return httpx.Response(200, json={})

    srv = use(monkeypatch, DelayedServer())
    monkeypatch.setattr(opencode_client, "OPENCODE_TIMEOUT", 0)
    with pytest.raises(RuntimeError, match="не вернул ответ"):
        opencode_client.chat([{"role": "user", "content": "первый вопрос"}], make_box())
    sid = store.opencode_session("T792HO98", "S-0043")
    assert store.active_prompt(sid)[0]

    srv.release = True
    monkeypatch.setattr(opencode_client, "OPENCODE_TIMEOUT", 1)
    answer = opencode_client.chat([{"role": "user", "content": "следующий вопрос"}], make_box())
    assert answer == "Ответ 2"
    assert srv.count("/prompt") == 2
    assert store.active_prompt(sid) == (False, None)


def test_identical_retry_returns_drained_answer_without_second_prompt(monkeypatch, env):
    class DelayedServer(LostServer):
        def __init__(self):
            super().__init__()
            self.release = False

        def post(self, url, json=None):
            self.calls.append(("POST", url, json))
            if url == "/api/session":
                self.messages[json["id"]] = []
                return httpx.Response(200, json={"data": {"id": json["id"]}})
            if url.endswith("/prompt"):
                return httpx.Response(200, json={})
            if url.endswith("/wait"):
                if self.release and not any(self.messages.values()):
                    self.session_no += 1
                    sid = url.split("/")[4]
                    self.messages[sid].insert(0, {
                        "id": f"assistant-{self.session_no}", "type": "assistant",
                        "content": [{"type": "text", "text": f"Ответ {self.session_no}"}]})
                return httpx.Response(204)
            return httpx.Response(200, json={})

    srv = use(monkeypatch, DelayedServer())
    monkeypatch.setattr(opencode_client, "OPENCODE_TIMEOUT", 0)
    prompt = "создай черновик по той же неисправности"
    with pytest.raises(RuntimeError, match="не вернул ответ"):
        opencode_client.chat([{"role": "user", "content": prompt}], make_box())
    sid = store.opencode_session("T792HO98", "S-0043")
    pending_box = store.toolbox_for(sid)
    pending_box.draft = {"ticket_id": "draft-1"}
    pending_box.confirmed_quotes = [{"evidence_id": "ev-1", "text": "цитата"}]
    store.save_turn_state(sid, pending_box)

    srv.release = True
    monkeypatch.setattr(opencode_client, "OPENCODE_TIMEOUT", 1)
    retry_box = make_box()
    answer = opencode_client.chat([{"role": "user", "content": prompt}], retry_box)
    assert answer == "Ответ 1"
    assert srv.count("/prompt") == 1
    assert retry_box.draft == {"ticket_id": "draft-1"}
    assert retry_box.confirmed_quotes == [{"evidence_id": "ev-1", "text": "цитата"}]
    assert store.active_prompt(sid) == (False, None)


def test_two_concurrent_turns_for_same_pair_are_serialized(monkeypatch, env):
    import threading
    import time

    srv = use(monkeypatch, LostServer())
    answers = []
    errors = []

    def request(text):
        try:
            answers.append(opencode_client.chat([{"role": "user", "content": text}], make_box()))
        except Exception as exc:  # propagate worker failures to the test thread
            errors.append(exc)

    original_post = srv.post

    def delayed_post(url, json=None):
        if url.endswith("/prompt"):
            time.sleep(0.03)
        return original_post(url, json)

    srv.post = delayed_post
    workers = [threading.Thread(target=request, args=(f"вопрос {i}",)) for i in range(2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=3)
    assert not errors
    assert len(answers) == 2
    assert sorted(answers) == ["Ответ механику", "Ответ механику"]
    assert len(srv.session_ids()) == 1
    assert srv.count("/prompt") == 2
