"""Клиент OpenCode. Пока заглушка: пишется только после пройденного спайка (Task 7c).

Файл существует, чтобы переключатель RUNTIME=opencode не падал на импорте,
а говорил по делу. Пустой успешный ответ здесь был бы хуже ошибки.
"""

from .tools import Toolbox


def chat(messages: list[dict], box: Toolbox) -> str:
    raise RuntimeError(
        "RUNTIME=opencode, но клиент OpenCode ещё не написан: спайк не пройден (Task 7b/7c). "
        "Поставьте RUNTIME=direct."
    )
