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

    def __call__(self, **kwargs):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def post(self, url, json=None):
        self.calls.append(("POST", url, json))
        if url == "/api/session":
            return httpx.Response(200, json={"data": {"id": json["id"]}})
        if url.endswith("/prompt"):
            if self.lose > 0:
                self.lose -= 1
                return httpx.Response(404, json={"message": "Session not found"})
            return httpx.Response(200, json={})
        if url.endswith("/wait"):
            return httpx.Response(204)
        return httpx.Response(200, json={})

    def get(self, url):
        self.calls.append(("GET", url, None))
        return httpx.Response(200, json={"data": [
            {"type": "assistant", "content": [{"type": "text", "text": "Ответ механику"}]}]})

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
