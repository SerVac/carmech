"""Проверка черновика заявки против того, что реально вернул поиск.

Модель не может сослаться на страницу, которой ей не показывали, и на чужой документ.
"""


def problems(draft: dict, served: set[tuple[str, int]], manuals: tuple[str, ...]) -> list[str]:
    found = []
    if not draft.get("operations"):
        found.append("пустой список работ")
    if not draft.get("conclusion"):
        found.append("пустой диагноз")
    refs = draft.get("references") or []
    if not refs:
        found.append("нет источников")
    for ref in refs:
        manual = ref.get("manual")
        page = ref.get("pdf_page")
        if manual not in manuals:
            found.append(f"чужой документ: {manual!r}")
        elif (manual, page) not in served:
            found.append(f"страница не выдавалась: {manual} с. {page}")
    return found
