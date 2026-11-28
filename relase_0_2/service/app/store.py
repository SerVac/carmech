"""SQLite: черновики, отправленные заявки, журнал вызовов, привязка сессий, история чата."""

import json
import sqlite3
import time
import uuid
from contextlib import nullcontext
from dataclasses import asdict
from threading import RLock

from .config import DB_PATH

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  vehicle_id TEXT NOT NULL, session_id TEXT NOT NULL,
  payload TEXT NOT NULL, ticket_id TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS calls(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT NOT NULL, tool TEXT NOT NULL,
  args TEXT NOT NULL, ok INTEGER NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(
  opencode_id TEXT PRIMARY KEY, vehicle_id TEXT NOT NULL, check_id TEXT NOT NULL,
  result TEXT, created_at TEXT NOT NULL, model TEXT);
CREATE TABLE IF NOT EXISTS active_turns(
  opencode_id TEXT PRIMARY KEY, rule TEXT NOT NULL, prompt_id TEXT,
  request_key TEXT, state TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  vehicle_id TEXT NOT NULL, check_id TEXT NOT NULL,
  role TEXT NOT NULL, text TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tool_evidence(
  vehicle_id TEXT NOT NULL, check_id TEXT NOT NULL, evidence_id TEXT NOT NULL,
  manual TEXT NOT NULL, pdf_page INTEGER NOT NULL, corpus_version TEXT NOT NULL,
  PRIMARY KEY(vehicle_id, check_id, evidence_id));
"""


def _db() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.executescript(_SCHEMA)
    # Старая база со sessions без model: DB_PATH меняется в тестах, поэтому без кэша.
    if "model" not in {row["name"] for row in con.execute("PRAGMA table_info(sessions)")}:
        try:
            with con:
                con.execute("ALTER TABLE sessions ADD COLUMN model TEXT")
        except sqlite3.OperationalError as exc:
            # Гонку потоков на ALTER глушим; «database is locked» и I/O — это реальные сбои.
            if "duplicate column name" not in str(exc):
                raise
    return con


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _insert_ticket(vehicle_id, session_id, payload, ticket_id) -> int:
    con = _db()
    with con:
        cur = con.execute(
            "INSERT INTO tickets(vehicle_id, session_id, payload, ticket_id, created_at) VALUES(?,?,?,?,?)",
            (vehicle_id, session_id, json.dumps(payload, ensure_ascii=False), ticket_id, _now()))
    con.close()
    return cur.lastrowid


def save_draft(vehicle_id: str, session_id: str, payload: dict) -> int:
    return _insert_ticket(vehicle_id, session_id, payload, None)


def save_sent(vehicle_id: str, session_id: str, payload: dict, ticket_id: str) -> int:
    return _insert_ticket(vehicle_id, session_id, payload, ticket_id)


def _rows(where: str, args: tuple) -> list[dict]:
    con = _db()
    rows = [dict(r) for r in con.execute(f"SELECT * FROM tickets WHERE {where} ORDER BY id", args)]
    con.close()
    for r in rows:
        r["payload"] = json.loads(r["payload"])
    return rows


def drafts() -> list[dict]:
    return _rows("ticket_id IS NULL", ())


def sent() -> list[dict]:
    return _rows("ticket_id IS NOT NULL", ())


def all_tickets() -> list[dict]:
    """Все заявки: черновики и отправленные, свежие первыми."""
    return _rows("1=1", ())[::-1]


def latest_draft(vehicle_id: str, check_id: str) -> dict | None:
    """Последний неотправленный черновик. Через OpenCode box.draft живёт в другом процессе."""
    con = _db()
    row = con.execute(
        "SELECT payload FROM tickets WHERE ticket_id IS NULL AND vehicle_id = ? AND session_id = ?"
        " ORDER BY id DESC LIMIT 1", (vehicle_id, check_id)).fetchone()
    con.close()
    return json.loads(row["payload"]) if row else None


def log_call(session_id: str, tool: str, args: dict, ok: bool) -> None:
    con = _db()
    with con:
        con.execute("INSERT INTO calls(session_id, tool, args, ok, created_at) VALUES(?,?,?,?,?)",
                    (session_id, tool, json.dumps(args, ensure_ascii=False), int(ok), _now()))
    con.close()


def calls(session_id: str) -> list[dict]:
    con = _db()
    rows = [dict(r) for r in con.execute("SELECT * FROM calls WHERE session_id = ? ORDER BY id", (session_id,))]
    con.close()
    for r in rows:
        r["ok"] = bool(r["ok"])
    return rows


_boxes: dict[str, object] = {}
_turns_lock = RLock()


def _build_box(vehicle_id, check_id, result, rule):
    from .tools import Toolbox

    box = Toolbox(vehicle_id, check_id, rule)
    box.result = result
    box.corpus_version, box.evidence = check_evidence(vehicle_id, check_id)
    return box


def bind_session(opencode_session_id: str, vehicle_id: str, check_id: str,
                 result: dict | None = None, *, box=None, rule=None, prompt_id=None,
                 request_key: str | None = None, model: tuple[str, str] | None = None) -> None:
    from . import gate

    if box is None:
        if rule is None:
            rule = gate.route_diagnosis(result) if result else gate.route_chat(None)
        box = _build_box(vehicle_id, check_id, result, rule)
    with _turns_lock:
        con = _db()
        with con:
            # bind идёт на каждом ходе: model, выбранную в сессии, не затираем.
            con.execute(
                "INSERT INTO sessions(opencode_id, vehicle_id, check_id, result, created_at, model)"
                " VALUES(?,?,?,?,?,?)"
                " ON CONFLICT(opencode_id) DO UPDATE SET vehicle_id = excluded.vehicle_id,"
                " check_id = excluded.check_id, result = excluded.result,"
                " created_at = excluded.created_at,"
                " model = COALESCE(excluded.model, sessions.model)",
                (opencode_session_id, vehicle_id, check_id,
                 json.dumps(result, ensure_ascii=False) if result else None, _now(),
                 json.dumps([model[0], model[1]]) if model else None))
            con.execute(
                "INSERT OR REPLACE INTO active_turns(opencode_id, rule, prompt_id, request_key, state)"
                " VALUES(?,?,?,?,?)",
                (opencode_session_id, json.dumps(asdict(box.gate)), prompt_id, request_key, "{}"))
        con.close()
        box.turn_lock = RLock()
        _boxes[opencode_session_id] = box


def active_prompt(opencode_session_id: str) -> tuple[bool, str | None]:
    con = _db()
    row = con.execute("SELECT prompt_id FROM active_turns WHERE opencode_id = ?",
                      (opencode_session_id,)).fetchone()
    con.close()
    return (True, row["prompt_id"]) if row else (False, None)


def active_request(opencode_session_id: str) -> str | None:
    con = _db()
    row = con.execute("SELECT request_key FROM active_turns WHERE opencode_id = ?",
                      (opencode_session_id,)).fetchone()
    con.close()
    return row["request_key"] if row else None


def finish_turn(opencode_session_id: str) -> None:
    with _turns_lock:
        box = _boxes.get(opencode_session_id)
    with box.turn_lock if box is not None else nullcontext():
        with _turns_lock:
            con = _db()
            with con:
                con.execute("DELETE FROM active_turns WHERE opencode_id = ?", (opencode_session_id,))
            con.close()
            _boxes.pop(opencode_session_id, None)


def unbind_session(opencode_session_id: str) -> None:
    finish_turn(opencode_session_id)
    con = _db()
    with con:
        con.execute("DELETE FROM sessions WHERE opencode_id = ?", (opencode_session_id,))
    con.close()


def opencode_session(vehicle_id: str, check_id: str) -> str | None:
    con = _db()
    row = con.execute("SELECT opencode_id FROM sessions WHERE vehicle_id = ? AND check_id = ? ORDER BY rowid DESC",
                      (vehicle_id, check_id)).fetchone()
    con.close()
    return row["opencode_id"] if row else None


def session_model(opencode_session_id: str) -> tuple[str, str] | None:
    """Модель, на которой открыта сессия OpenCode: (provider_id, model_id)."""
    con = _db()
    row = con.execute("SELECT model FROM sessions WHERE opencode_id = ?",
                      (opencode_session_id,)).fetchone()
    con.close()
    if row is None or not row["model"]:
        return None
    try:
        provider_id, model_id = json.loads(row["model"])
    except (ValueError, TypeError):
        return None
    return (provider_id, model_id) if provider_id and model_id else None


def set_session_model(opencode_session_id: str, provider_id: str, model_id: str) -> None:
    con = _db()
    with con:
        con.execute("UPDATE sessions SET model = ? WHERE opencode_id = ?",
                    (json.dumps([provider_id, model_id]), opencode_session_id))
    con.close()


def toolbox_for(opencode_session_id: str):
    from .gate import Gate

    with _turns_lock:
        con = _db()
        row = con.execute(
            "SELECT vehicle_id, check_id, result, rule, state FROM sessions "
            "JOIN active_turns USING(opencode_id) WHERE opencode_id = ?",
            (opencode_session_id,)).fetchone()
        con.close()
        if row is None:
            return None
        box = _boxes.get(opencode_session_id)
        if box is not None:
            return box
        rule = json.loads(row["rule"])
        rule["allowed"] = tuple(rule["allowed"])
        try:
            box = _build_box(row["vehicle_id"], row["check_id"],
                             json.loads(row["result"]) if row["result"] else None, Gate(**rule))
        except LookupError:
            return None
        state = json.loads(row["state"])
        box.searches_used = state.get("searches_used", 0)
        box.confirmed_quotes = state.get("confirmed_quotes", [])
        box.draft = state.get("draft")
        box.turn_lock = RLock()
        _boxes[opencode_session_id] = box
        return box


def save_turn_state(opencode_session_id: str, box) -> None:
    con = _db()
    with con:
        con.execute("UPDATE active_turns SET state = ? WHERE opencode_id = ?",
                    (json.dumps({"searches_used": box.searches_used,
                                 "confirmed_quotes": box.confirmed_quotes,
                                 "draft": box.draft}, ensure_ascii=False), opencode_session_id))
    con.close()


def save_message(vehicle_id: str, check_id: str, role: str, text: str) -> None:
    con = _db()
    with con:
        con.execute("INSERT INTO messages(vehicle_id, check_id, role, text, created_at) VALUES(?,?,?,?,?)",
                    (vehicle_id, check_id, role, text, _now()))
    con.close()


def messages(vehicle_id: str, check_id: str, limit: int = 20) -> list[dict]:
    con = _db()
    rows = [dict(r) for r in con.execute(
        "SELECT role, text FROM messages WHERE vehicle_id = ? AND check_id = ? ORDER BY id DESC LIMIT ?",
        (vehicle_id, check_id, limit))]
    con.close()
    return [{"role": r["role"], "text": r["text"]} for r in reversed(rows)]


def save_evidence(vehicle_id: str, check_id: str, evidence_id: str,
                  evidence: dict, corpus_version: str) -> None:
    con = _db()
    with con:
        con.execute(
            "DELETE FROM tool_evidence WHERE vehicle_id = ? AND check_id = ? AND corpus_version <> ?",
            (vehicle_id, check_id, corpus_version),
        )
        con.execute(
            "INSERT OR REPLACE INTO tool_evidence(vehicle_id, check_id, evidence_id, manual, pdf_page, corpus_version)"
            " VALUES(?,?,?,?,?,?)",
            (vehicle_id, check_id, evidence_id, evidence["manual"], evidence["pdf_page"], corpus_version),
        )
    con.close()


def clear_evidence(vehicle_id: str, check_id: str) -> None:
    con = _db()
    with con:
        con.execute("DELETE FROM tool_evidence WHERE vehicle_id = ? AND check_id = ?",
                    (vehicle_id, check_id))
    con.close()


def check_evidence(vehicle_id: str, check_id: str) -> tuple[str | None, dict[str, dict]]:
    con = _db()
    rows = con.execute(
        "SELECT evidence_id, manual, pdf_page, corpus_version FROM tool_evidence "
        "WHERE vehicle_id = ? AND check_id = ?",
        (vehicle_id, check_id),
    ).fetchall()
    con.close()
    if not rows:
        return None, {}
    version = rows[0]["corpus_version"]
    return version, {
        row["evidence_id"]: {"manual": row["manual"], "pdf_page": row["pdf_page"],
                             "corpus_version": row["corpus_version"]}
        for row in rows
    }


def new_session_id() -> str:
    return f"ses_{uuid.uuid4().hex}"
