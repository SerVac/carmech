from app import verify

MANUAL = "236-3902150-Б РЭ"
EVIDENCE = {"ev-27": {"manual": MANUAL, "pdf_page": 27, "corpus_version": "rev-7"}}
ENGINE = "ЯМЗ-236М2"


def good_draft(text="Проверьте датчик давления масла"):
    return {
        "anomaly_type": "F02", "conclusion": "Низкое давление масла",
        "operations": ["Проверить датчик давления масла"], "spare_parts": [],
        "references": [{"engine_model": ENGINE, "evidence_id": "ev-27",
                        "manual": MANUAL, "pdf_page": 27,
                        "text": text}],
    }


def test_good_reference_is_verified(monkeypatch):
    sent = []
    monkeypatch.setattr(verify.kb_client, "quote", lambda payload: sent.append(payload) or {
        "quote_supported": True, "normative_confirmed": False})
    assert verify.problems(good_draft(), EVIDENCE, ENGINE) == []
    assert sent[0]["engine_model"] == ENGINE
    assert sent[0]["evidence_id"] == "ev-27"


def test_evidence_from_other_check_is_rejected(monkeypatch):
    monkeypatch.setattr(verify.kb_client, "quote", lambda payload: (_ for _ in ()).throw(
        AssertionError("must reject before API")))
    draft = good_draft()
    draft["references"][0]["evidence_id"] = "foreign"
    assert verify.problems(draft, EVIDENCE, ENGINE)


def test_mismatched_page_is_rejected_before_quote(monkeypatch):
    monkeypatch.setattr(verify.kb_client, "quote", lambda payload: (_ for _ in ()).throw(
        AssertionError("must reject before API")))
    draft = good_draft()
    draft["references"][0]["pdf_page"] = 28
    assert verify.problems(draft, EVIDENCE, ENGINE)


def test_base_quote_rejection_is_a_problem(monkeypatch):
    monkeypatch.setattr(verify.kb_client, "quote", lambda payload: {
        "quote_supported": False, "normative_confirmed": False})
    assert verify.problems(good_draft(), EVIDENCE, ENGINE)


def test_numeric_value_needs_normative_confirmation(monkeypatch):
    monkeypatch.setattr(verify.kb_client, "quote", lambda payload: {
        "quote_supported": True, "normative_confirmed": False})
    assert any("numeric" in problem for problem in verify.problems(
        good_draft("10 кПа"), EVIDENCE, ENGINE))


def test_base_timeout_blocks_reference(monkeypatch):
    def timeout(payload):
        raise TimeoutError("base timeout")
    monkeypatch.setattr(verify.kb_client, "quote", timeout)
    assert any("unavailable" in problem for problem in verify.problems(good_draft(), EVIDENCE, ENGINE))


def test_reference_cannot_claim_another_engine(monkeypatch):
    monkeypatch.setattr(verify.kb_client, "quote", lambda payload: (_ for _ in ()).throw(
        AssertionError("must reject before API")))
    draft = good_draft()
    draft["references"][0]["engine_model"] = "ЗМЗ-40905.10"
    assert verify.problems(draft, EVIDENCE, ENGINE)


def test_empty_operations_and_references_are_rejected():
    draft = good_draft()
    draft["operations"] = []
    draft["references"] = []
    problems = verify.problems(draft, EVIDENCE, ENGINE)
    assert any("operations" in problem for problem in problems)
    assert any("sources" in problem for problem in problems)


def test_only_currently_confirmed_quotes_present_in_answer_are_returned():
    quotes = [
        {"quote_supported": True, "text": "Снимите крышку\nклапанов.", "manual": MANUAL,
         "pdf_page": 27, "evidence_id": "ev-27", "normative_confirmed": False},
        {"quote_supported": True, "text": "Старое подтверждение", "manual": MANUAL,
         "pdf_page": 28, "evidence_id": "ev-old", "normative_confirmed": True},
        {"quote_supported": False, "text": "Не подтверждено", "manual": MANUAL,
         "pdf_page": 27, "evidence_id": "ev-27", "normative_confirmed": False},
    ]
    found = verify.filter_confirmed_quotes("Инструкция: Снимите крышку клапанов.", quotes)
    assert found == [{"quote_supported": True, "text": "Снимите крышку\nклапанов.", "manual": MANUAL,
                     "pdf_page": 27, "evidence_id": "ev-27", "normative_confirmed": False}]


def test_filter_rejects_missing_or_malformed_source():
    quotes = [
        {"quote_supported": True, "text": "Текст есть", "manual": MANUAL,
         "pdf_page": "27"},
        {"quote_supported": True, "text": "Текст есть", "pdf_page": 27},
    ]
    assert verify.filter_confirmed_quotes("Текст есть", quotes) == []


def test_sanitize_answer_removes_unverified_and_non_normative_numeric_citations():
    confirmed = [
        {"quote_supported": True, "text": "Проверьте крепление.", "normative_confirmed": False},
        {"quote_supported": True, "text": "Давление 10 кПа.", "normative_confirmed": False},
    ]
    answer = "«Проверьте крепление.» Затем «Давление 10 кПа.» и «несуществующая цитата»."
    assert verify.sanitize_answer(answer, confirmed) == (
        "«Проверьте крепление.» Затем (цитату не удалось подтвердить) и "
        "(цитату не удалось подтвердить)."
    )


def test_sanitize_keeps_normative_numeric_citation():
    confirmed = [{"quote_supported": True, "text": "Давление 10 кПа.",
                  "normative_confirmed": True}]
    assert verify.sanitize_answer("Норма: «Давление 10 кПа.»", confirmed) == (
        "Норма: «Давление 10 кПа.»"
    )


def test_engine_model_digits_alone_do_not_require_normative_confirmation():
    confirmed = [{"quote_supported": True, "text": f"Модель {ENGINE}.",
                  "normative_confirmed": False}]
    assert verify.sanitize_answer(
        f"Двигатель: «Модель {ENGINE}.»", confirmed, engine_model=ENGINE
    ) == f"Двигатель: «Модель {ENGINE}.»"
    assert verify._has_numeric_value(f"Модель {ENGINE}.", ENGINE) is False
