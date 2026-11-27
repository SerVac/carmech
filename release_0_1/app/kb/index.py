"""Поиск по тексту страниц руководств. Без индекса, без эмбеддингов.

Корпус — около 1743 страниц, поэтому полный перебор дешевле любой инфраструктуры.
"""

import re

_WORD = re.compile(r"[а-яёa-z0-9]+")

# Длинные окончания первыми, иначе «ами» съест основу.
_SUFFIX = ("иями", "ями", "ами", "ов", "ев", "ий", "ый", "ая", "ое", "ые", "ие", "ия",
           "ии", "ой", "ей", "ам", "ям", "ах", "ях", "ом", "ем", "ы", "и", "а", "я",
           "о", "е", "у", "ю", "ь")

STOP = frozenset({"при", "для", "или", "если", "как", "что", "это", "его", "её", "их",
                  "на", "по", "из", "от", "до", "не", "ни", "но", "же", "ли", "то"})


def stem(word: str) -> str:
    w = word.lower().replace("ё", "е")
    for s in _SUFFIX:
        if w.endswith(s) and len(w) - len(s) >= 4:
            return w[: -len(s)]
    return w


def terms_of(text: str) -> list[str]:
    return [stem(w) for w in _WORD.findall(text.lower())
            if len(w) >= 3 and w not in STOP]


class PageIndex:
    def __init__(self, pages: list[dict]):
        self.pages = pages
        self._terms = [set(terms_of(p["text"])) for p in pages]

    def has_pages(self, manuals: tuple[str, ...]) -> bool:
        return any(p["manual"] in manuals for p in self.pages)

    def search(self, query: str, manuals: tuple[str, ...], limit: int = 4) -> list[dict]:
        wanted = terms_of(query)
        if not wanted:
            return []
        rows = []
        for page, page_terms in zip(self.pages, self._terms):
            if page["manual"] not in manuals:
                continue
            matched = [t for t in wanted if t in page_terms]
            if matched:
                rows.append({**page, "matched": matched, "ratio": len(matched) / len(wanted)})
        # Сначала страницы, где совпали все слова, потом по числу совпадений.
        rows.sort(key=lambda r: (-r["ratio"], r["manual"], r["page"]))
        return rows[:limit]
