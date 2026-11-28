"""HTTP-клиент OpenCode с повторным использованием диалогов."""

import hashlib
import threading
import time

import httpx

from . import settings, store
from .config import (MODEL_PROVIDERS, OPENCODE_AGENT, OPENCODE_DEFAULT_MODEL, OPENCODE_DIRECTORY,
                     OPENCODE_PASSWORD, OPENCODE_TIMEOUT, OPENCODE_URL)
from .tools import Toolbox

POLL_INTERVAL = 1.0

_locks_guard = threading.Lock()
_turn_locks: dict[tuple[str, str], threading.Lock] = {}


class _SessionLost(Exception):
    """404 на промпте: OpenCode не знает привязанную сессию."""


class _TurnFailed(Exception):
    """Ход в OpenCode завершился ошибкой провайдера: текста не будет."""

    def __init__(self, error: dict | None = None):
        super().__init__("ход завершился ошибкой провайдера")
        self.error = error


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


def _since(messages: list[dict], after_id: str | None) -> list[dict] | None:
    """Сообщения после прежней границы; None — границу в истории не нашли."""
    if after_id is None:
        return messages
    if after_id.startswith("count:"):
        previous_count = int(after_id.removeprefix("count:"))
        return messages[:max(0, len(messages) - previous_count)]
    for index, msg in enumerate(messages):
        if _message_id(msg) == after_id:
            return messages[:index]
    return None


def _assistant_text(messages: list[dict], after_id: str | None = None) -> str:
    """Read only completed assistant messages after the previous history boundary."""
    fresh = _since(messages, after_id)
    if fresh is None:
        # Without the old boundary the page does not prove that a response is fresh.
        return ""

    for msg in fresh:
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


def _assistant_error(messages: list[dict], after_id: str | None = None) -> dict | None:
    """Ошибка провайдера в assistant-сообщении после границы: текста у такого хода не будет."""
    fresh = _since(messages, after_id)
    if fresh is None:
        return None
    for msg in fresh:
        info = msg.get("info") or {}
        if msg.get("type") != "assistant" and info.get("role") != "assistant":
            continue
        error = msg.get("error") or info.get("error")
        if error is not None:
            return error if isinstance(error, dict) else {}
        if (msg.get("finish") or info.get("finish")) == "error":
            return {}
    return None


def _history_boundary(messages: list[dict]) -> str:
    return (_message_id(messages[0]) if messages else None) or f"count:{len(messages)}"


def _create_session(client: httpx.Client, box: Toolbox, model: tuple[str, str] | None) -> str:
    ses_id = store.new_session_id()
    payload = {"id": ses_id, "agent": OPENCODE_AGENT, "location": {"directory": OPENCODE_DIRECTORY}}
    if model:
        payload["model"] = {"providerID": model[0], "id": model[1]}
    _check(client.post("/api/session", json=payload), "/api/session")
    # Строку в sessions создаёт bind_session внутри _send; модель уходит туда же.
    return ses_id


def _apply_model(client: httpx.Client, box: Toolbox, ses_id: str, model: tuple[str, str]) -> bool:
    """Переключение сохраняет контекст сессии, в отличие от создания новой."""
    r = client.post(f"/api/session/{ses_id}/model",
                    json={"model": {"providerID": model[0], "id": model[1]}})
    if r.status_code >= 400:
        # 404 тут неоднозначен (нет сессии ИЛИ модель неприменима), а настоящую потерю
        # сессии ловит 404 на /api/message перед switch. Модель — опция: диалог важнее.
        store.log_call(box.session_id, "model_switch_failed",
                       {"session": ses_id, "status": r.status_code}, False)
        return False
    store.set_session_model(ses_id, model[0], model[1])
    return True


def _send(client: httpx.Client, ses_id: str, prompt: str, box: Toolbox,
          boundary: str | None, request_key: str,
          model: tuple[str, str] | None = None) -> None:
    # Сохранить привязку и активный ход до вызова инструментов OpenCode.
    store.bind_session(ses_id, box.vehicle_id, box.session_id, box.result,
                       box=box, prompt_id=boundary, request_key=request_key, model=model)
    r = client.post(f"/api/session/{ses_id}/prompt", json={"text": prompt})
    if r.status_code == 404:
        raise _SessionLost(ses_id)
    if r.status_code >= 400:
        # 5xx на промпте (перезапуск контейнера) так же не даёт ответа: ход не оставляем.
        # Клиентские исключения сюда не попадают — там неизвестно, принял ли сервер запрос.
        store.finish_turn(ses_id)
    _check(r, f"/api/session/{ses_id}/prompt")


def _await_text(client: httpx.Client, ses_id: str, after_id: str | None = None) -> str:
    deadline = time.monotonic() + OPENCODE_TIMEOUT
    _check(client.post(f"/api/experimental/session/{ses_id}/wait"), "/wait", allow=(404, 503))
    while True:
        messages = _messages(client, ses_id)
        if _since(messages, after_id) is None:
            # Граница исчезла из истории: дочитать ход нельзя, ждать нечего.
            raise _TurnFailed({"type": "stale_boundary"})
        text = _assistant_text(messages, after_id)
        if text:
            return text
        error = _assistant_error(messages, after_id)
        if error is not None:
            # Ход мёртв: ждать нечего, повтор на другой модели решает вызывающий.
            raise _TurnFailed(error)
        if time.monotonic() >= deadline:
            raise RuntimeError("OpenCode не вернул ответ ассистента за отведённое время")
        time.sleep(POLL_INTERVAL)


def _log_turn_failed(box: Toolbox, ses_id: str, exc: _TurnFailed) -> None:
    # Только тип и статус: сообщение провайдера бывает длинным и в лог не нужно.
    error = exc.error or {}
    store.log_call(box.session_id, "turn_failed",
                   {"session": ses_id, "type": error.get("type"), "status": error.get("status")},
                   False)


def _turn_failed_error(model: tuple[str, str] | None, exc: _TurnFailed) -> RuntimeError:
    error = exc.error or {}
    name = "/".join(model) if model else "по умолчанию"
    return RuntimeError(f"OpenCode: модель {name} недоступна "
                        f"({error.get('type')} {error.get('status')})")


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
            except _TurnFailed as exc:
                # Ход умер с ошибкой провайдера: снять его, иначе он вечно блокирует
                # сессию, и ответить на текущий вопрос обычным путём ниже.
                store.finish_turn(ses_id)
                _log_turn_failed(box, ses_id, exc)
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

    try:
        selected = settings.get_selection()
    except settings.SettingsError:
        # Настройки — опция: без postgres диагностика идёт на модели по умолчанию.
        selected = None

    for attempt in range(2):
        created = not ses_id
        if created:
            ses_id = _create_session(client, box, selected)
        try:
            previous = _messages(client, ses_id)
            boundary = _history_boundary(previous)
            model = selected
            if not created:
                stored = store.session_model(ses_id)
                target = selected
                if target is None and stored:
                    # Сброс настроек возвращает сессию, застрявшую на «мёртвой» модели,
                    # на модель по умолчанию; без сохранённой модели вызовов не делаем.
                    target = _default_model()
                if target and target != stored:
                    if _apply_model(client, box, ses_id, target):
                        model = target
                    else:
                        model = stored  # switch не удался: остаёмся на прежней
            _send(client, ses_id, prompt, box, boundary, request_key, model=model)
            try:
                text = _await_text(client, ses_id, boundary)
            except _TurnFailed as exc:
                store.finish_turn(ses_id)
                _log_turn_failed(box, ses_id, exc)
                default = _default_model()
                if (exc.error or {}).get("type") == "stale_boundary":
                    # Граница потеряна: другая модель дочитать ход тоже не сможет.
                    raise _turn_failed_error(model, exc) from exc
                if attempt == 0 and default and model != default:
                    # Модель, выбранную в настройках, провайдер отверг: вторая попытка
                    # уходит на модель по умолчанию. selected сбрасываем, иначе повтор
                    # снова возьмёт мёртвую модель; запись модели в сессию при этом
                    # остаётся — COALESCE в bind_session её сохранит.
                    store.set_session_model(ses_id, *default)
                    selected = None
                    continue
                raise _turn_failed_error(model or default, exc) from exc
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
            with _client() as client:
                return _chat_locked(messages, box, client)
        except httpx.HTTPError as e:
            raise RuntimeError(f"нет связи с OpenCode ({OPENCODE_URL}): {e}") from e


def _client() -> httpx.Client:
    return httpx.Client(base_url=OPENCODE_URL, auth=("opencode", OPENCODE_PASSWORD),
                        timeout=OPENCODE_TIMEOUT)


def list_models() -> list[dict]:
    """Каталог чат-моделей OpenCode плоским списком для страницы настроек."""
    if not OPENCODE_PASSWORD:
        raise RuntimeError("OPENCODE_PASSWORD не задан: клиенту OpenCode нужен пароль сервера")
    try:
        with _client() as client:
            r = client.get("/api/model", params={"types": "chat",
                                                 "location[directory]": OPENCODE_DIRECTORY})
            _check(r, "/api/model")
            catalog = r.json().get("data", [])
    except httpx.HTTPError as e:
        raise RuntimeError(f"нет связи с OpenCode ({OPENCODE_URL}): {e}") from e
    items = [{"provider_id": item["providerID"], "id": item["id"],
              "name": item.get("name") or item["id"],
              "tools": bool((item.get("capabilities") or {}).get("tools"))}
             for item in catalog if item.get("providerID") and item.get("id")]
    # /api/model знает и модели самого OpenCode: в настройках показываем только наших.
    return [m for m in items if not MODEL_PROVIDERS or m["provider_id"] in MODEL_PROVIDERS]


def _default_model() -> tuple[str, str] | None:
    provider, _, model_id = OPENCODE_DEFAULT_MODEL.partition("/")
    return (provider, model_id) if provider and model_id else None
