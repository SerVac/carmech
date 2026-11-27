"""Точка входа для агента. Какой цикл внутри — решает конфиг, не вызывающий код."""

from . import agent
from .config import RUNTIME
from .tools import Toolbox


def chat(messages: list[dict], box: Toolbox) -> str:
    if RUNTIME == "opencode":
        from .opencode_client import chat as opencode_chat
        return opencode_chat(messages, box)
    return agent.chat(messages, box)
