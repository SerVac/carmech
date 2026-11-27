"""HTTP-клиент OpenCode с повторным использованием диалогов."""

import hashlib
import threading
import time

import httpx

from . import store
from .config import OPENCODE_AGENT, OPENCODE_DIRECTORY, OPENCODE_PASSWORD, OPENCODE_TIMEOUT, OPENCODE_URL
from .tools import Toolbox

POLL_INTERVAL = 1.0

_locks_guard = threading.Lock()
_turn_locks: dict[tuple[str, str], threading.Lock] = {}


class _SessionLost(Exception):
    """404 на промпте: OpenCode не знает привязанную сессию."""


def _turn_lock(box: Toolbox) -> threading.Lock:
    key = (box.vehicle_id, box.session_id)
    with _locks_guard:
        return _turn_locks.setdefault(key, threading.Lock())


def _check(r: httpx.Response, url: str, allow: tuple[int, ...] = ()) -> httpx.Response:
    if r.status_code == 401:
        raise RuntimeError("OpenCode отказал в доступе (401): проверьте OPENCODE_PASSWORD")
    if r.status_code >= 400 and r.status_code not in allow:
        raise RuntimeError(f"OpenCode ответил {r.status_code} на {url}")
    return r


def _messages(client: httpx.Client, ses_id: str) -> list[dict]:
    r = client.get(f"/api/session/{ses_id}/message")
    if r.status_code == 404:
        raise _SessionLost(ses_id)
    _check(r, "/message")
    return r.json().get("data", [])


def _message_id(msg: dict) -> str | None:
    info = msg.get("info") or {}
    value = msg.get("id") or info.get("id")
    return str(value) if value is not None else None


def _assistant_text(messages: list[dict], after_id: str | None = None) -> str:
    """Read only completed assistant messages after the previous history boundary."""
    if after_id is not None:
        if after_id.startswith("count:"):
            previous_count = int(after_id.removeprefix("count:"))
            messages = messages[:max(0, len(messages) - previous_count)]
        else:
            for index, msg in enumerate(messages):
                if _message_id(msg) == after_id:
                    messages = messages[:index]
                    break
            else:
                # Without the old boundary the page does not prove that a response is fresh.
                return ""

    for msg in messages:
        info = msg.get("info") or {}
        if msg.get("type") != "assistant" and info.get("role") != "assistant":
            continue
        finish = msg.get("finish") or info.get("finish")
        if finish in {"tool-calls", "tool_calls", "tool_call", "tool"}:
            continue
        parts = msg.get("content") or msg.get("parts") or []
        text_parts = []
        for part in parts:
            if part.get("type") == "tool":
                text_parts.clear()
            elif part.get("type") == "text":
                text_parts.append(part.get("text", ""))
        text = "".join(text_parts)
        if text.strip():
            return text
    return ""


def _history_boundary(messages: list[dict]) -> str:
    return (_message_id(messages[0]) if messages else None) or f"count:{len(messages)}"


def _create_session(client: httpx.Client, box: Toolbox) -> str:
    ses_id = store.new_session_id()
    _check(client.post("/api/session", json={"id": ses_id, "agent": OPENCODE_AGENT,
                                             "location": {"directory": OPENCODE_DIRECTORY}}),
           "/api/session")
    return ses_id


def _send(client: httpx.Client, ses_id: str, prompt: str, box: Toolbox,
          boundary: str | None, request_key: str) -> None:
    # Сохранить привязку и активный ход до вызова инструментов OpenCode.
    store.bind_session(ses_id, box.vehicle_id, box.session_id, box.result,
                       box=box, prompt_id=boundary, request_key=request_key)
    r = client.post(f"/api/session/{ses_id}/prompt", json={"text": prompt})
    if r.status_code == 404:
        raise _SessionLost(ses_id)
    if 400 <= r.status_code < 500:
        store.finish_turn(ses_id)
    _check(r, f"/api/session/{ses_id}/prompt")


def _await_text(client: httpx.Client, ses_id: str, after_id: str | None = None) -> str:
    deadline = time.monotonic() + OPENCODE_TIMEOUT
    _check(client.post(f"/api/experimental/session/{ses_id}/wait"), "/wait", allow=(404, 503))
    while True:
        messages = _messages(client, ses_id)
        text = _assistant_text(messages, after_id)
        if text:
            return text
        if time.monotonic() >= deadline:
            raise RuntimeError("OpenCode не вернул ответ ассистента за отведённое время")
        time.sleep(POLL_INTERVAL)


def _chat_locked(messages: list[dict], box: Toolbox, client: httpx.Client) -> str:
    prompt = messages[-1]["content"]
    request_key = hashlib.sha256(
        f"{box.gate.mode}\0{prompt}".encode("utf-8")
    ).hexdigest()
    ses_id = store.opencode_session(box.vehicle_id, box.session_id)
    had_existing_session = ses_id is not None
    context_lost = False
    if ses_id:
        active, boundary = store.active_prompt(ses_id)
        if active:
            active_key = store.active_request(ses_id)
            # Предыдущий запрос мог завершиться тайм-аутом на стороне web. Дождаться его
            # результата прежде чем отправлять новый вопрос в ту же сессию.
            try:
                completed_text = _await_text(client, ses_id, boundary)
            except _SessionLost:
                store.unbind_session(ses_id)
                context_lost = True
                ses_id = None
            else:
                completed_box = store.toolbox_for(ses_id)
                store.finish_turn(ses_id)
                if active_key == request_key:
                    if completed_box is not None:
                        box.draft = completed_box.draft
                        box.confirmed_quotes = list(completed_box.confirmed_quotes)
                    if context_lost:
                        return "Контекст предыдущего диалога потерян. " + completed_text
                    return completed_text

    for attempt in range(2):
        if not ses_id:
            ses_id = _create_session(client, box)
        try:
            previous = _messages(client, ses_id)
            boundary = _history_boundary(previous)
            _send(client, ses_id, prompt, box, boundary, request_key)
            text = _await_text(client, ses_id, boundary)
            store.finish_turn(ses_id)
            if context_lost:
                return "Контекст предыдущего диалога потерян. " + text
            return text
        except _SessionLost:
            lost_id = ses_id
            store.log_call(box.session_id, "session_lost", {"session": lost_id}, False)
            store.unbind_session(lost_id)
            context_lost = context_lost or had_existing_session
            if attempt:
                raise RuntimeError(f"OpenCode потерял сессию дважды: {lost_id}. Проверьте контейнер opencode")
            ses_id = None
    raise RuntimeError("Не удалось открыть сессию OpenCode")


def chat(messages: list[dict], box: Toolbox) -> str:
    if not OPENCODE_PASSWORD:
        raise RuntimeError("OPENCODE_PASSWORD не задан: клиенту OpenCode нужен пароль сервера")
    with _turn_lock(box):
        try:
            with httpx.Client(base_url=OPENCODE_URL, auth=("opencode", OPENCODE_PASSWORD),
                              timeout=OPENCODE_TIMEOUT) as client:
                return _chat_locked(messages, box, client)
        except httpx.HTTPError as e:
            raise RuntimeError(f"нет связи с OpenCode ({OPENCODE_URL}): {e}") from e
