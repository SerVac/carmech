"""Какие инструменты доступны модели. Решает состояние проверки, не модель.

Ни одна функция здесь не читает description: текст от ML — недоверенный ввод.
"""

from dataclasses import dataclass

MODE_FIXED = "fixed"      # модели нет, ответ собирает код
MODE_ANOMALY = "anomaly"  # есть отклонение, можно искать и собрать черновик
MODE_ASK = "ask"          # свободный вопрос механика

_DIAGNOSIS_TOOLS = ("search_manual", "mechanic_kb_quote", "create_ticket")
_ASK_TOOLS = ("search_manual", "get_diagnosis", "mechanic_kb_quote")

_ANOMALY_STEPS = 4
_ANOMALY_SEARCHES = 2
_ASK_STEPS = 4
_ASK_SEARCHES = 2


@dataclass(frozen=True)
class Gate:
    mode: str
    allowed: tuple[str, ...]
    steps: int
    searches: int


def _blocked(result: dict | None) -> bool:
    if result is None:
        return False
    return result["status"] == "check_failed" or result["signal_quality"] == "bad"


def route_diagnosis(result: dict) -> Gate:
    if _blocked(result) or result["status"] == "normal":
        return Gate(MODE_FIXED, (), 0, 0)
    return Gate(MODE_ANOMALY, _DIAGNOSIS_TOOLS, _ANOMALY_STEPS, _ANOMALY_SEARCHES)


def route_chat(result: dict | None) -> Gate:
    if _blocked(result):
        return Gate(MODE_FIXED, (), 0, 0)
    return Gate(MODE_ASK, _ASK_TOOLS, _ASK_STEPS, _ASK_SEARCHES)
