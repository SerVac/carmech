"""SQLite: черновики, отправленные заявки, журнал вызовов, привязка сессий, история чата."""

import json
import sqlite3
import time
import uuid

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
  result TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  vehicle_id TEXT NOT NULL, check_id TEXT NOT NULL,
  role TEXT NOT NULL, text TEXT NOT NULL, created_at TEXT NOT NULL);
"""


def _db() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.executescript(_SCHEMA)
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


def bind_box(opencode_session_id: str, box) -> None:
    """Живой Toolbox сессии: served, draft и счётчик поисков переживают вызовы /mcp.

    Без этого каждый запрос /mcp строит новый Toolbox: лимит поиска не работает,
    а черновик, собранный через /mcp, не виден обработчику /api/check.
    """
    if box is not None:
        _boxes[opencode_session_id] = box


def _build_box(vehicle_id: str, check_id: str, result: dict | None):
    """Toolbox по карточке машины. Двигатель берётся из неё, не из аргументов модели."""
    from . import gate, vehicles
    from .tools import Toolbox

    try:
        vehicles.engine_of(vehicle_id)
    except LookupError:
        return None
    # Результат проверки нужен create_ticket: anomaly_type и urgency считаются по нему.
    rule = gate.route_diagnosis(result) if result else gate.route_chat(None)
    box = Toolbox(vehicle_id, check_id, rule)
    box.result = result
    return box


def bind_session(opencode_session_id: str, vehicle_id: str, check_id: str,
                 result: dict | None = None) -> None:
    """Пишется до первого промпта: иначе первый же вызов инструмента получит unknown_session."""
    con = _db()
    with con:
        con.execute(
            "INSERT OR REPLACE INTO sessions(opencode_id, vehicle_id, check_id, result, created_at)"
            " VALUES(?,?,?,?,?)",
            (opencode_session_id, vehicle_id, check_id,
             json.dumps(result, ensure_ascii=False) if result else None, _now()))
    con.close()
    bind_box(opencode_session_id, _build_box(vehicle_id, check_id, result))


def unbind_session(opencode_session_id: str) -> None:
    _boxes.pop(opencode_session_id, None)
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


def toolbox_for(opencode_session_id: str):
    """Toolbox сессии. БД — источник правды, кэш нужен только ради served и draft."""
    con = _db()
    row = con.execute("SELECT vehicle_id, check_id, result FROM sessions WHERE opencode_id = ?",
                      (opencode_session_id,)).fetchone()
    con.close()
    if row is None:
        _boxes.pop(opencode_session_id, None)
        return None
    box = _boxes.get(opencode_session_id)
    if box is not None and box.session_id == row["check_id"]:
        return box
    result = json.loads(row["result"]) if row["result"] else None
    box = _build_box(row["vehicle_id"], row["check_id"], result)
    bind_box(opencode_session_id, box)
    return box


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


def new_session_id() -> str:
    return f"ses_{uuid.uuid4().hex}"
