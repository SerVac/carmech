import time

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


def test_point_number_is_not_a_numeric_normative(monkeypatch):
    monkeypatch.setattr(verify.kb_client, "quote", lambda payload: {
        "quote_supported": True, "normative_confirmed": False})
    draft = good_draft("3. Проверку состояния ремней привода вспомогательных агрегатов")
    assert verify.problems(draft, EVIDENCE, ENGINE) == []


def test_real_number_behind_a_point_number_is_still_a_normative(monkeypatch):
    monkeypatch.setattr(verify.kb_client, "quote", lambda payload: {
        "quote_supported": True, "normative_confirmed": False})
    draft = good_draft("3. Проверьте натяжение ремня, зазор 0,25-0,3 мм")
    assert any("numeric" in problem for problem in verify.problems(draft, EVIDENCE, ENGINE))


def test_section_number_is_not_a_numeric_normative():
    assert not verify._has_numeric_value("6.4.2 Регулировка зазоров в клапанном механизме:")
    assert verify._has_numeric_value("6.4.2 Регулировка зазоров 0,25-0,3 мм")


def test_dot_decimal_is_still_a_numeric_normative(monkeypatch):
    monkeypatch.setattr(verify.kb_client, "quote", lambda payload: {
        "quote_supported": True, "normative_confirmed": False})
    for text in ("зазор 0.25 мм", "зазор 2.5 мм"):
        assert any("numeric" in problem for problem in verify.problems(
            good_draft(text), EVIDENCE, ENGINE)), text


def test_deep_section_number_is_not_a_numeric_normative(monkeypatch):
    monkeypatch.setattr(verify.kb_client, "quote", lambda payload: {
        "quote_supported": True, "normative_confirmed": False})
    assert verify.problems(good_draft("236.01.01 РК"), EVIDENCE, ENGINE) == []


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
                     "pdf_page": 27, "evidence_id": "ev-27", "normative_confirmed": False,
                     "title": "ЯМЗ-236М2. Руководство по эксплуатации 236-3902150-Б РЭ, 2010"}]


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


TITLE = "ЯМЗ-236М2. Руководство по эксплуатации 236-3902150-Б РЭ, 2010"
ZMZ = "Руководство по эксплуатации, техническому обслуживанию и ремонту"
ZMZ_TITLE = ("ЗМЗ-40904.10 и ЗМЗ-40905.10. Руководство по эксплуатации, "
             "техническому обслуживанию и ремонту, издание десятое, 2025")


def confirmed(text="Проверьте крепление.", manual=MANUAL, page=27, evidence="ev-27",
              normative=False, supported=True):
    return {"quote_supported": supported, "text": text, "manual": manual,
            "pdf_page": page, "evidence_id": evidence, "normative_confirmed": normative}


def test_title_of_known_and_unknown_manual():
    assert verify.title_of(MANUAL) == TITLE
    assert verify.title_of(ZMZ) == ZMZ_TITLE
    assert verify.title_of("Неизвестный документ") == "Неизвестный документ"


def test_filter_confirmed_quotes_titles_unknown_manual_by_itself():
    found = verify.filter_confirmed_quotes("Текст есть", [
        {"quote_supported": True, "text": "Текст есть", "manual": "custom", "pdf_page": 3}])
    assert found[0]["title"] == "custom"


def test_sanitize_replaces_invented_document_name():
    assert verify.sanitize_answer(
        "Зазор «Проверьте крепление.» (ПАО, стр. 1).", [confirmed()]) == (
        "Зазор «Проверьте крепление.» (источник не подтверждён).")
    assert verify.sanitize_answer(
        "Выдержка «Проверьте крепление.» (  ПАО ,  стр. PDF 1 )", [confirmed()]) == (
        "Выдержка «Проверьте крепление.» (источник не подтверждён)")


def test_sanitize_removes_invented_name_around_unconfirmed_quote():
    # Реальный ответ агента: название вложено вокруг снятой цитаты.
    assert verify.sanitize_answer(
        "Зазор «Проверьте крепление» (ПАО (цитату не удалось подтвердить), стр. 1)",
        [confirmed()]) == (
        "Зазор (цитату не удалось подтвердить) (источник не подтверждён)")


def test_sanitize_keeps_confirmed_document_name_and_page():
    answer = f"«Проверьте крепление.» ({TITLE}, стр. 27)"
    assert verify.sanitize_answer(answer, [confirmed()]) == answer
    assert verify.sanitize_answer(f"({MANUAL}, с. 27)", [confirmed()]) == f"({MANUAL}, с. 27)"
    assert verify.sanitize_answer(f"({TITLE}, стр. PDF 27)", [confirmed()]) == (
        f"({TITLE}, стр. PDF 27)")


def test_sanitize_keeps_cross_reference_without_document_name():
    answer = "Смотрите процедуру (см. стр. 169) и таблицу."
    assert verify.sanitize_answer(answer, [confirmed()]) == answer
    assert verify.sanitize_answer(answer, []) == answer


def test_sanitize_expands_confirmed_marker():
    assert verify.sanitize_answer(
        "Зазор «Проверьте крепление.» [[src:ev-27]]", [confirmed()]) == (
        f"Зазор «Проверьте крепление.» {TITLE}, стр. PDF 27")


def test_sanitize_drops_marker_of_unconfirmed_quote():
    assert verify.sanitize_answer(
        "Зазор [[src:ev-27]]", [confirmed(supported=False)]) == (
        "Зазор (источник не подтверждён)")


def test_sanitize_drops_marker_without_quotes():
    assert verify.sanitize_answer("Зазор [[src:ev-27]]", None) == "Зазор (источник не подтверждён)"
    assert verify.sanitize_answer("Зазор [[src:ev-27]]", []) == "Зазор (источник не подтверждён)"


def test_sanitize_does_not_expand_unconfirmed_numeric_marker():
    assert verify.sanitize_answer(
        "Момент [[src:ev-27]]", [confirmed("Момент 10 Н·м.", normative=False)]) == (
        "Момент (источник не подтверждён)")
    assert verify.sanitize_answer(
        "Момент [[src:ev-27]]", [confirmed("Момент 10 Н·м.", normative=True)]) == (
        f"Момент {TITLE}, стр. PDF 27")


def test_sanitize_replaces_invented_company_abbreviation():
    assert verify.sanitize_answer("Зазор (ПАО, стр. 1).", [confirmed()]) == (
        "Зазор (источник не подтверждён).")


def test_sanitize_replaces_page_range_of_unconfirmed_source():
    for pages in ("1–2", "1 и 2"):
        assert verify.sanitize_answer(f"Зазор (ПАО, стр. {pages}).", [confirmed()]) == (
            "Зазор (источник не подтверждён).")


def test_sanitize_replaces_reference_without_parentheses():
    assert verify.sanitize_answer("Зазор ПАО, стр. 1.", [confirmed()]) == (
        "Зазор (источник не подтверждён).")


def test_sanitize_replaces_dash_and_semicolon_reference_separators():
    for tail in ("— стр. 1", "; стр 1"):
        assert verify.sanitize_answer(f"Зазор (ПАО {tail}).", [confirmed()]) == (
            "Зазор (источник не подтверждён).")


def test_sanitize_replaces_name_with_nested_parentheses():
    assert verify.sanitize_answer("Зазор (ПАО ((x)), стр. 1).", [confirmed()]) == (
        "Зазор (источник не подтверждён).")


def test_sanitize_keeps_measurement_with_page():
    answer = "Ход штока (95,5 мм, стр. 169) проверяйте."
    assert verify.sanitize_answer(answer, [confirmed()]) == answer


def test_sanitize_keeps_figure_cross_reference_with_page():
    answer = "Смотрите (см. рис. 5, стр. 169)."
    assert verify.sanitize_answer(answer, [confirmed()]) == answer


def test_sanitize_keeps_confirmed_title_with_its_page():
    answer = f"Зазор ({TITLE}, стр. 27)."
    assert verify.sanitize_answer(answer, [confirmed()]) == answer


def test_sanitize_replaces_confirmed_title_with_other_page():
    assert verify.sanitize_answer(f"Зазор ({TITLE}, стр. 900).", [confirmed()]) == (
        "Зазор (источник не подтверждён).")


def test_sanitize_keeps_confirmed_manual_with_its_page():
    answer = f"Зазор ({MANUAL}, стр. 27)."
    assert verify.sanitize_answer(answer, [confirmed()]) == answer


def test_sanitize_expands_uppercase_marker():
    assert verify.sanitize_answer("Зазор [[SRC:ev-27]]", [confirmed()]) == (
        f"Зазор {TITLE}, стр. PDF 27")


def test_title_of_survives_missing_manuals_file(monkeypatch, tmp_path):
    monkeypatch.setattr(verify, "DATA", tmp_path)
    verify._titles.cache_clear()
    try:
        assert verify.title_of(MANUAL) == MANUAL
    finally:
        verify._titles.cache_clear()


def test_sanitize_replaces_whole_bracket_with_one_notice():
    answer = f"(ПАО, стр. 1; {MANUAL}, стр. 169)"
    found = verify.sanitize_answer(answer, [confirmed()])
    assert found == "(источник не подтверждён)"
    assert found.count("(источник не подтверждён)") == 1
    assert "ПАО" not in found and MANUAL not in found


def test_sanitize_keeps_bracket_when_every_reference_is_confirmed():
    answer = f"({MANUAL}, стр. 27; {TITLE}, стр. 27)"
    assert verify.sanitize_answer(answer, [confirmed()]) == answer


def test_sanitize_keeps_prose_inside_figure_reference():
    answer = "Проверьте (см. рис. 3. Момент затяжки, стр. 12) отверткой."
    assert verify.sanitize_answer(answer, [confirmed()]) == answer


def test_sanitize_keeps_measurements_tables_figures_and_ranges():
    for reference in ("(момент 210 Н·м, стр. 12)", "(см. табл. 4, стр. 88)",
                      "(рис. 5–7, стр. 169)", "(0,15–0,25 мм, стр. 41)"):
        assert verify.sanitize_answer(f"Зазор {reference}.", [confirmed()]) == (
            f"Зазор {reference}.")


def test_sanitize_replaces_name_after_page():
    for answer in ("Зазор (ПАО. стр. 1).", "Зазор (стр. 1, ПАО)."):
        assert verify.sanitize_answer(answer, [confirmed()]) == (
            "Зазор (источник не подтверждён).")


def test_title_of_survives_non_string_title(monkeypatch, tmp_path):
    (tmp_path / "manuals.json").write_text(
        f'{{"{MANUAL}": {{"title": "object"}}}}', encoding="utf-8")
    monkeypatch.setattr(verify, "DATA", tmp_path)
    verify._titles.cache_clear()
    try:
        assert verify.title_of(MANUAL) == MANUAL
    finally:
        verify._titles.cache_clear()


def test_sanitize_keeps_confirmed_manual_title_with_page():
    answer = f"Диаметр 95,5 мм ({ZMZ}, стр. 169)."
    assert verify.sanitize_answer(answer, [confirmed(manual=ZMZ, page=169)]) == answer


def test_sanitize_handles_large_input_fast():
    answers = ("(" * 10_000 + "Зазор" + ")" * 10_000,
               " " * 30_000 + "Зазор, стр. 1",
               "(" * 20_000 + "ПАО, стр. 1)")
    for answer in answers:
        started = time.monotonic()
        found = verify.sanitize_answer(answer, [confirmed()])
        assert time.monotonic() - started < 1.0
        assert found
    assert found == "(" * 19_999 + "(источник не подтверждён)"


def test_sanitize_replaces_reference_next_to_broken_parentheses():
    # Лишняя ")", лишняя "(" и ")(" посреди текста не должны рвать ответ.
    for answer, expected in (
            ("Зазор )( ПАО, стр. 1", "Зазор )( (источник не подтверждён)"),
            ("Зазор (ПАО, стр. 1))", "Зазор (источник не подтверждён))"),
            ("Зазор (ПАО, стр. 1", "Зазор ((источник не подтверждён)")):
        assert verify.sanitize_answer(answer, [confirmed()]) == expected


def test_sanitize_replaces_adjacent_brackets_one_for_one():
    plate = "(источник не подтверждён)"
    assert verify.sanitize_answer(
        "(ПАО, стр. 1)(ПАО, стр. 2)(ПАО, стр. 3)", [confirmed()]) == plate * 3
    assert verify.sanitize_answer("(ПАО, стр. 1) Зазор", [confirmed()]) == f"{plate} Зазор"
    assert verify.sanitize_answer("Зазор (ПАО, стр. 1)", [confirmed()]) == f"Зазор {plate}"


def test_sanitize_replaces_reference_across_newline():
    assert verify.sanitize_answer("Зазор (ПАО,\nстр. 1).", [confirmed()]) == (
        "Зазор (источник не подтверждён).")


def test_sanitize_keeps_bracket_with_confirmed_marker():
    # Маркер внутри скобки: литерал маркера не должен портить сравнение имени.
    answer = f"({MANUAL} [[src:ev-27]], стр. 27)"
    found = verify.sanitize_answer(answer, [confirmed()])
    assert found == f"({MANUAL} {TITLE}, стр. PDF 27, стр. 27)"
    assert "(источник не подтверждён)" not in found


def test_sanitize_replaces_bracket_with_marker_and_invented_name():
    found = verify.sanitize_answer("Зазор (ПАО [[src:ev-27]], стр. 1).", [confirmed()])
    assert found == "Зазор (источник не подтверждён)."
    assert found.count("(источник не подтверждён)") == 1
    assert TITLE not in found


def test_sanitize_keeps_manual_with_its_page_after_page_mark_shift():
    # Ведущий \s* убран: match.start() сдвинулся к разделителю, но имя срезано целиком.
    answer = f"Зазор ({MANUAL}, стр. 27)."
    assert verify.sanitize_answer(answer, [confirmed()]) == answer
    assert verify.sanitize_answer(
        "Зазор " + " " * 50 + "ПАО, стр. 1.", [confirmed()]) == (
        "Зазор " + " " * 50 + "(источник не подтверждён).")
