from app import agent, gate, runtime, tools


def make_box():
    return tools.Toolbox("T792HO98", "S-0043",
                         gate.route_diagnosis({"status": "anomaly", "signal_quality": "good"}))


def test_direct_is_the_default(monkeypatch):
    monkeypatch.setattr(runtime, "RUNTIME", "direct")
    monkeypatch.setattr(agent, "chat", lambda m, b: "прямой")
    assert runtime.chat([{"role": "user", "content": "x"}], make_box()) == "прямой"


def test_switch_picks_opencode(monkeypatch):
    import app.opencode_client as oc
    monkeypatch.setattr(runtime, "RUNTIME", "opencode")
    monkeypatch.setattr(oc, "chat", lambda m, b: "через opencode")
    assert runtime.chat([{"role": "user", "content": "x"}], make_box()) == "через opencode"


def test_unwritten_opencode_client_fails_loudly(monkeypatch):
    import pytest
    import app.opencode_client as oc
    monkeypatch.setattr(runtime, "RUNTIME", "opencode")
    with pytest.raises(RuntimeError, match="спайк"):
        oc.chat([{"role": "user", "content": "x"}], make_box())
