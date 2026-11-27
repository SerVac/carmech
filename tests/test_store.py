from app import store


def test_draft_and_sent_are_stored(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    did = store.save_draft("M333YK47", "S-0005", {"conclusion": "x"})
    sid = store.save_sent("M333YK47", "S-0005", {"conclusion": "x"}, "TKT-0001")
    assert did == 1 and sid == 2
    assert store.drafts()[0]["session_id"] == "S-0005"
    assert store.sent()[0]["ticket_id"] == "TKT-0001"


def test_calls_are_logged_in_order(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    store.log_call("S-0005", "search_manual", {"query": "масло"}, True)
    store.log_call("S-0005", "create_ticket", {}, False)
    rows = store.calls("S-0005")
    assert [r["tool"] for r in rows] == ["search_manual", "create_ticket"]
    assert rows[1]["ok"] is False


def test_messages_keep_order(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    store.save_message("T792HO98", "S-0043", "user", "вопрос")
    store.save_message("T792HO98", "S-0043", "assistant", "ответ")
    assert store.messages("T792HO98", "S-0043") == [
        {"role": "user", "text": "вопрос"},
        {"role": "assistant", "text": "ответ"},
    ]
