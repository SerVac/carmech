import sqlite3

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

def test_legacy_database_preserves_draft_and_untrusted_dialogue_is_inactive(tmp_path, monkeypatch):
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as connection:
        connection.executescript("""
            CREATE TABLE tickets(id INTEGER PRIMARY KEY, vehicle_id TEXT NOT NULL,
                session_id TEXT NOT NULL, payload TEXT NOT NULL, ticket_id TEXT, created_at TEXT NOT NULL);
            CREATE TABLE sessions(opencode_id TEXT PRIMARY KEY, vehicle_id TEXT NOT NULL,
                check_id TEXT NOT NULL, result TEXT, created_at TEXT NOT NULL);
            INSERT INTO tickets VALUES(1, 'T792HO98', 'S-0043', '{"conclusion":"saved"}', NULL, 'legacy');
            INSERT INTO sessions VALUES('old-dialogue', 'T792HO98', 'S-0043', NULL, 'legacy');
        """)
    connection.close()
    monkeypatch.setattr(store, "DB_PATH", path)
    assert store.latest_draft("T792HO98", "S-0043") == {"conclusion": "saved"}
    assert store.opencode_session("T792HO98", "S-0043") == "old-dialogue"
    assert store.toolbox_for("old-dialogue") is None
    store.bind_session("old-dialogue", "T792HO98", "S-0043")
    assert store.toolbox_for("old-dialogue") is not None
    store.finish_turn("old-dialogue")
    assert store.toolbox_for("old-dialogue") is None
    assert store.opencode_session("T792HO98", "S-0043") == "old-dialogue"


def test_session_model_survives_rebinding_on_legacy_schema(tmp_path, monkeypatch):
    # Старая база без колонки model: миграция в _db и upsert не затирают выбор.
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as connection:
        connection.executescript("""
            CREATE TABLE sessions(opencode_id TEXT PRIMARY KEY, vehicle_id TEXT NOT NULL,
                check_id TEXT NOT NULL, result TEXT, created_at TEXT NOT NULL);
        """)
    connection.close()
    monkeypatch.setattr(store, "DB_PATH", path)
    store.bind_session("ses_m", "T792HO98", "S-0043")
    assert store.session_model("ses_m") is None
    store.set_session_model("ses_m", "ai302", "haiku")
    store.bind_session("ses_m", "T792HO98", "S-0043", {"status": "anomaly", "signal_quality": "good"})
    assert store.session_model("ses_m") == ("ai302", "haiku")
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE sessions SET model = 'not json' WHERE opencode_id = 'ses_m'")
    assert store.session_model("ses_m") is None


def test_column_added_by_another_process_opens_without_error(tmp_path, monkeypatch):
    # Гонка миграции: колонку уже добавил другой поток; открытие базы не должно падать.
    path = tmp_path / "raced.db"
    with sqlite3.connect(path) as connection:
        connection.executescript("""
            CREATE TABLE sessions(opencode_id TEXT PRIMARY KEY, vehicle_id TEXT NOT NULL,
                check_id TEXT NOT NULL, result TEXT, created_at TEXT NOT NULL);
        """)
        connection.execute("ALTER TABLE sessions ADD COLUMN model TEXT")
    connection.close()
    monkeypatch.setattr(store, "DB_PATH", path)
    store.bind_session("ses_r", "T792HO98", "S-0043", model=("ai302", "haiku"))
    assert store.session_model("ses_r") == ("ai302", "haiku")
