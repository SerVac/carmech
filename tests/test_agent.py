import json

from app import agent, gate, tools
from app.kb.index import PageIndex

PAGES = [{"manual": "236-3902150-Б РЭ", "page": 27,
          "text": "При низком давлении масла проверьте датчик давления."}]


class FakeModel:
    """Отдаёт заранее заданную последовательность сообщений."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []

    def __call__(self, payload):
        self.requests.append(payload)
        return self.replies.pop(0)


def make_box():
    box = tools.Toolbox("T792HO98", "S-0043",
                        gate.route_diagnosis({"status": "anomaly", "signal_quality": "good"}))
    box.index = PageIndex(PAGES)
    return box


def test_plain_answer_needs_one_call(monkeypatch):
    model = FakeModel([{"content": "Привет"}])
    monkeypatch.setattr(agent, "_request", model)
    assert agent.chat([{"role": "user", "content": "привет"}], make_box()) == "Привет"
    assert len(model.requests) == 1


def test_tool_call_is_executed_and_result_is_returned(monkeypatch):
    tool_call = {"id": "c1", "type": "function",
                 "function": {"name": "search_manual", "arguments": json.dumps({"query": "масло"})}}
    model = FakeModel([
        {"content": None, "tool_calls": [tool_call]},
        {"content": "На странице 27 проверьте датчик."},
    ])
    monkeypatch.setattr(agent, "_request", model)
    box = make_box()
    text = agent.chat([{"role": "user", "content": "что за шум"}], box)
    assert "27" in text
    assert ("236-3902150-Б РЭ", 27) in box.served


def test_step_ceiling_is_enforced(monkeypatch):
    tool_call = {"id": "c1", "type": "function",
                 "function": {"name": "search_manual", "arguments": json.dumps({"query": "масло"})}}
    model = FakeModel([{"content": None, "tool_calls": [tool_call]}] * 10)
    monkeypatch.setattr(agent, "_request", model)
    box = make_box()
    text = agent.chat([{"role": "user", "content": "x"}], box)
    assert "число шагов" in text
    assert len(model.requests) == box.gate.steps


def test_system_prompt_is_first(monkeypatch):
    model = FakeModel([{"content": "ок"}])
    monkeypatch.setattr(agent, "_request", model)
    agent.chat([{"role": "user", "content": "x"}], make_box())
    assert model.requests[0]["messages"][0] == {"role": "system", "content": agent.SYSTEM}
