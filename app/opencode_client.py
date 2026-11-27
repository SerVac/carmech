"""Клиент OpenCode V2: сессия, привязка для /mcp, промпт, ответ ассистента."""

import time

import httpx

from . import store
from .config import OPENCODE_AGENT, OPENCODE_DIRECTORY, OPENCODE_PASSWORD, OPENCODE_TIMEOUT, OPENCODE_URL
from .tools import Toolbox

POLL_INTERVAL = 1.0


class _SessionLost(Exception):
    """404 на промпте: сервер не знает сессию (пересоздание контейнера, чужой инстанс)."""


def _check(r: httpx.Response, url: str, allow: tuple[int, ...] = ()) -> httpx.Response:
    if r.status_code == 401:
        raise RuntimeError("OpenCode отказал в доступе (401): проверьте OPENCODE_PASSWORD")
    if r.status_code >= 400 and r.status_code not in allow:
        raise RuntimeError(f"OpenCode ответил {r.status_code} на {url}")
    return r


def _assistant_text(messages: list[dict]) -> str:
    """Текст последнего ответа ассистента. Части type=tool пропускаем: это вызовы инструментов."""
    # shortcut: ответ берётся из одного последнего сообщения ассистента (data идёт свежими
    # первыми); если ответ когда-то начнут дробить на несколько сообщений — склеивать здесь
    for msg in messages:
        if msg.get("type") == "assistant":
            text = "".join(p.get("text", "") for p in msg.get("content", []) if p.get("type") == "text")
            if text.strip():
                return text
    return ""


def _start(client: httpx.Client, prompt: str, box: Toolbox) -> str:
    """Создать сессию, привязать и поставить промпт. Возвращает ID сессии."""
    ses_id = store.new_session_id()
    _check(client.post("/api/session", json={"id": ses_id, "agent": OPENCODE_AGENT,
                                             "location": {"directory": OPENCODE_DIRECTORY}}),
           "/api/session")
    # /mcp находит сессию по _meta: привязка обязана быть раньше промпта
    store.bind_session(ses_id, box.vehicle_id, box.session_id, box.result)
    r = client.post(f"/api/session/{ses_id}/prompt", json={"text": prompt})
    if r.status_code == 404:
        raise _SessionLost(ses_id)
    _check(r, f"/api/session/{ses_id}/prompt")
    return ses_id


def _await_text(client: httpx.Client, ses_id: str) -> str:
    deadline = time.monotonic() + OPENCODE_TIMEOUT
    _check(client.post(f"/api/experimental/session/{ses_id}/wait"), "/wait", allow=(404, 503))
    while True:
        r = _check(client.get(f"/api/session/{ses_id}/message"), "/message")
        text = _assistant_text(r.json().get("data", []))
        if text:
            return text
        if time.monotonic() >= deadline:
            raise RuntimeError("OpenCode не вернул ответ ассистента за отведённое время")
        time.sleep(POLL_INTERVAL)


def chat(messages: list[dict], box: Toolbox) -> str:
    if not OPENCODE_PASSWORD:
        raise RuntimeError("OPENCODE_PASSWORD не задан: клиенту OpenCode нужен пароль сервера")
    prompt = messages[-1]["content"]
    try:
        with httpx.Client(base_url=OPENCODE_URL, auth=("opencode", OPENCODE_PASSWORD),
                          timeout=OPENCODE_TIMEOUT) as c:
            try:
                ses_id = _start(c, prompt, box)
            except _SessionLost as lost:
                # мёртвая привязка иначе осталась бы в sessions и всплыла в opencode_session()
                store.log_call(box.session_id, "session_lost", {"session": str(lost)}, False)
                store.unbind_session(str(lost))
                try:
                    ses_id = _start(c, prompt, box)
                except _SessionLost as again:
                    store.unbind_session(str(again))
                    raise RuntimeError(
                        f"OpenCode потерял сессию дважды: {lost} и {again}. Проверьте контейнер opencode"
                    ) from None
            return _await_text(c, ses_id)
    except httpx.HTTPError as e:
        raise RuntimeError(f"нет связи с OpenCode ({OPENCODE_URL}): {e}") from e
