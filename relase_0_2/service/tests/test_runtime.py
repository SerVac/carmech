from app import gate, runtime, tools


def make_box():
    return tools.Toolbox("T792HO98", "S-0043",
                         gate.route_diagnosis({"status": "anomaly", "signal_quality": "good"}))


def test_runtime_uses_opencode(monkeypatch):
    import app.opencode_client as oc
    monkeypatch.setattr(oc, "chat", lambda m, b: "через opencode")
    assert runtime.chat([{"role": "user", "content": "x"}], make_box()) == "через opencode"


def test_missing_password_fails_loudly(monkeypatch):
    import pytest
    import app.opencode_client as oc
    monkeypatch.setattr(oc, "OPENCODE_PASSWORD", "")
    with pytest.raises(RuntimeError, match="OPENCODE_PASSWORD"):
        runtime.chat([{"role": "user", "content": "x"}], make_box())
