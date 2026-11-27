from . import opencode_client
from .tools import Toolbox


def chat(messages: list[dict], box: Toolbox) -> str:
    return opencode_client.chat(messages, box)
