import json

from app import agent, gate, tools


class FakeModel:
    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []

    def __call__(self, payload):
        self.requests.append(payload)
        return self.replies.pop(0)


def make_box():
    return tools.Toolbox("T792HO98", "S-0043",
                         gate.route_diagnosis({"status": "anomaly", "signal_quality": "good"}))


def stub_search(monkeypatch):
    monkeypatch.setattr(tools.kb_client, "search", lambda *args, **kwargs: {
        "corpus_version": "rev-7", "pages": [{"evidence_id": "ev-27",
            "manual": "manual-a", "pdf_page": 27,
            "matched_fragments": [{"text": "Check the oil pressure sensor."}]}]})


def test_plain_answer_needs_one_call(monkeypatch):
    model = FakeModel([{"content": "hello"}])
    monkeypatch.setattr(agent, "_request", model)
    assert agent.chat([{"role": "user", "content": "hello"}], make_box()) == "hello"
    assert len(model.requests) == 1


def test_tool_call_is_executed_and_result_is_returned(monkeypatch):
    stub_search(monkeypatch)
    tool_call = {"id": "c1", "type": "function",
                 "function": {"name": "search_manual", "arguments": json.dumps({"query": "oil"})}}
    model = FakeModel([
        {"content": None, "tool_calls": [tool_call]},
        {"content": "See page 27."},
    ])
    monkeypatch.setattr(agent, "_request", model)
    box = make_box()
    text = agent.chat([{"role": "user", "content": "what noise?"}], box)
    assert "27" in text
    assert list(box.evidence) == ["ev-27"]


def test_step_ceiling_is_enforced(monkeypatch):
    stub_search(monkeypatch)
    tool_call = {"id": "c1", "type": "function",
                 "function": {"name": "search_manual", "arguments": json.dumps({"query": "oil"})}}
    model = FakeModel([{"content": None, "tool_calls": [tool_call]}] * 10)
    monkeypatch.setattr(agent, "_request", model)
    box = make_box()
    text = agent.chat([{"role": "user", "content": "x"}], box)
    assert "число шагов" in text
    assert len(model.requests) == box.gate.steps


def test_system_prompt_is_first(monkeypatch):
    model = FakeModel([{"content": "ok"}])
    monkeypatch.setattr(agent, "_request", model)
    agent.chat([{"role": "user", "content": "x"}], make_box())
    assert model.requests[0]["messages"][0] == {"role": "system", "content": agent.SYSTEM}
