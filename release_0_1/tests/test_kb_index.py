from app.kb.index import PageIndex, stem

PAGES = [
    {"manual": "236-3902150-Б РЭ", "page": 27,
     "text": "При низком давлении масла проверьте датчик давления и маслоприёмник."},
    {"manual": "236-3902150-Б РЭ", "page": 28,
     "text": "Регулировка тепловых зазоров клапанного механизма производится на холодном двигателе."},
    {"manual": "536.3902150 РЭ", "page": 5,
     "text": "При низком давлении масла замените фильтр."},
]
MANUALS = ("236-3902150-Б РЭ",)


def test_stem_collapses_russian_endings():
    assert stem("давления") == stem("давление") == "давлен"
    assert stem("масла") == stem("масло")


def test_search_finds_page_by_stem():
    got = PageIndex(PAGES).search("низкое давление масла", MANUALS)
    assert got[0]["page"] == 27


def test_search_never_leaves_the_manuals():
    got = PageIndex(PAGES).search("низкое давление масла", MANUALS)
    assert all(r["manual"] in MANUALS for r in got)


def test_search_returns_empty_when_nothing_matches():
    assert PageIndex(PAGES).search("турбокомпрессор наддув", MANUALS) == []


def test_unknown_manual_is_not_a_silent_empty_result():
    index = PageIndex(PAGES)
    assert index.has_pages(MANUALS) is True
    assert index.has_pages(("нет такого",)) is False


def test_empty_index_has_no_pages():
    assert PageIndex([]).has_pages(MANUALS) is False
