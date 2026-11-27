from app import verify

MANUALS = ("236-3902150-Б РЭ", "236.01.01 РК")


def good_draft():
    return {
        "anomaly_type": "F02",
        "conclusion": "Низкое давление масла",
        "operations": ["Проверить датчик давления масла"],
        "spare_parts": [],
        "references": [{"manual": "236-3902150-Б РЭ", "pdf_page": 27}],
    }


def test_good_draft_has_no_problems():
    served = {("236-3902150-Б РЭ", 27)}
    assert verify.problems(good_draft(), served, MANUALS) == []


def test_page_not_served_is_rejected():
    served = {("236-3902150-Б РЭ", 28)}
    assert "не выдавалась" in " ".join(verify.problems(good_draft(), served, MANUALS))


def test_foreign_manual_is_rejected():
    served = {("536.3902150 РЭ", 27)}
    draft = good_draft()
    draft["references"] = [{"manual": "536.3902150 РЭ", "pdf_page": 27}]
    assert "чужой документ" in " ".join(verify.problems(draft, served, MANUALS))


def test_empty_operations_rejected():
    draft = good_draft()
    draft["operations"] = []
    assert verify.problems(draft, set(), MANUALS)


def test_empty_references_rejected():
    draft = good_draft()
    draft["references"] = []
    assert verify.problems(draft, set(), MANUALS)
