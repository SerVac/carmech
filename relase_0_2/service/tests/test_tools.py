import pytest

from app import gate, tools, vehicles, verify

MANUAL = "236-3902150-Б РЭ"
EVIDENCE = "ev-27"
EXCERPT = "При низком давлении масла проверьте датчик давления и маслоприёмник."


@pytest.fixture
def box(monkeypatch, tmp_path):
    monkeypatch.setattr(tools.store, "DB_PATH", tmp_path / "tools.db")
    b = tools.Toolbox("T792HO98", "S-0043",
                      gate.route_diagnosis({"status": "anomaly", "signal_quality": "good"}))
    b.result = {"anomaly_type": "F02", "anomaly_score": 0.85, "confidence": 0.8,
                "signal_quality": "good", "status": "anomaly"}
    return b


def search_result():
    return {"corpus_version": "rev-7", "retrieval": "hybrid", "reranked": True,
            "pages": [{"evidence_id": EVIDENCE, "manual": MANUAL, "pdf_page": 27,
                       "matched_fragments": [{"text": EXCERPT}],
                       "has_continuation": False}]}


def valid_quote(payload):
    assert payload["engine_model"] == vehicles.engine_of("T792HO98")
    assert payload["evidence_id"] == EVIDENCE
    assert payload["manual"] == MANUAL and payload["pdf_page"] == 27
    assert payload["text"] == EXCERPT
    return {"quote_supported": True, "normative_confirmed": False}


def reference(box, **overrides):
    return {"engine_model": box.engine_model, "evidence_id": EVIDENCE, "manual": MANUAL,
            "pdf_page": 27, "text": EXCERPT, **overrides}


def test_schemas_include_search_quote_and_ticket(box):
    names = [schema["function"]["name"] for schema in box.schemas()]
    assert names == ["search_manual", "mechanic_kb_quote", "create_ticket"]


def test_search_uses_bound_engine_records_evidence_and_returns_page_alias(box, monkeypatch):
    calls = []
    monkeypatch.setattr(tools.kb_client, "search",
                        lambda engine, text, limit: calls.append((engine, text, limit)) or search_result())
    out = box.call("search_manual", {"query": "низкое давление масла"})
    assert calls == [(vehicles.engine_of("T792HO98"), "низкое давление масла", 4)]
    assert out["pages"][0] == {"evidence_id": EVIDENCE, "manual": MANUAL, "pdf_page": 27,
                               "page": 27, "text": EXCERPT,
                               "matched_fragments": [{"text": EXCERPT}], "has_continuation": False}
    assert out["corpus_version"] == box.corpus_version == "rev-7"
    assert box.evidence[EVIDENCE] == {"manual": MANUAL, "pdf_page": 27, "corpus_version": "rev-7"}


def test_search_has_no_engine_argument(box):
    schema = next(s for s in box.schemas() if s["function"]["name"] == "search_manual")
    assert "engine_model" not in schema["function"]["parameters"]["properties"]


def test_search_budget_is_enforced(box, monkeypatch):
    calls = []
    monkeypatch.setattr(tools.kb_client, "search",
                        lambda *args, **kwargs: calls.append(args) or {"corpus_version": "rev", "pages": []})
    box.call("search_manual", {"query": "масло"})
    box.call("search_manual", {"query": "масло"})
    assert box.call("search_manual", {"query": "масло"})["error"] == "budget_exhausted"
    assert len(calls) == 2


def test_search_no_hit_is_distinct_from_budget_or_failure(box, monkeypatch):
    monkeypatch.setattr(tools.kb_client, "search", lambda *args, **kwargs: {
        "corpus_version": "rev-7", "pages": [], "retrieval": "hybrid"})
    out = box.call("search_manual", {"query": "not present"})
    assert out["pages"] == [] and out["no_hit"] is True


def test_search_reports_unavailable_base(box, monkeypatch):
    def unavailable(*args, **kwargs):
        raise TimeoutError("timeout")
    monkeypatch.setattr(tools.kb_client, "search", unavailable)
    assert box.call("search_manual", {"query": "масло"})["error"] == "knowledge_base_unavailable"


def test_quote_checks_evidence_source_and_text(box, monkeypatch):
    monkeypatch.setattr(tools.kb_client, "search", lambda *args, **kwargs: search_result())
    calls = []
    monkeypatch.setattr(tools.kb_client, "quote",
                        lambda payload: calls.append(payload) or valid_quote(payload))
    box.call("search_manual", {"query": "давление масла"})
    out = box.call("mechanic_kb_quote", {"engine_model": box.engine_model,
                                         "evidence_id": EVIDENCE, "manual": MANUAL,
                                         "pdf_page": 27, "text": EXCERPT})
    assert out["quote_supported"] is True
    assert len(calls) == 1


def test_quote_rejects_forged_or_mismatched_evidence(box, monkeypatch):
    monkeypatch.setattr(tools.kb_client, "quote", lambda payload: pytest.fail("must reject before API"))
    out = box.call("mechanic_kb_quote", {"engine_model": box.engine_model,
                                         "evidence_id": "foreign", "manual": MANUAL,
                                         "pdf_page": 27, "text": EXCERPT})
    assert out["quote_supported"] is False
    assert out["reason"] == "evidence_not_from_this_check"


def test_quote_rejects_another_engine(box, monkeypatch):
    monkeypatch.setattr(tools.kb_client, "quote", lambda payload: pytest.fail("must reject before API"))
    out = box.call("mechanic_kb_quote", {"engine_model": "ЗМЗ-40905.10",
                                         "evidence_id": EVIDENCE, "manual": MANUAL,
                                         "pdf_page": 27, "text": EXCERPT})
    assert out["quote_supported"] is False
    assert out["reason"] == "engine_model_mismatch"


def test_ticket_draft_is_not_sent_and_requires_verified_quote(box, monkeypatch):
    monkeypatch.setattr(tools.kb_client, "search", lambda *args, **kwargs: search_result())
    monkeypatch.setattr(tools.kb_client, "quote", valid_quote)
    sent = []
    monkeypatch.setattr(tools.clients, "create_ticket", lambda payload: sent.append(payload))
    box.call("search_manual", {"query": "давление масла"})
    out = box.call("create_ticket", {
        "conclusion": "Низкое давление масла", "operations": ["Проверить датчик давления"],
        "spare_parts": [], "references": [{"engine_model": box.engine_model,
                                             "evidence_id": EVIDENCE, "manual": MANUAL,
                                             "pdf_page": 27, "text": EXCERPT}],
    })
    assert out["status"] == "pending_confirmation"
    assert sent == []


def test_ticket_with_unserved_evidence_is_refused(box, monkeypatch):
    monkeypatch.setattr(tools.kb_client, "quote", lambda payload: pytest.fail("must reject before API"))
    out = box.call("create_ticket", {
        "conclusion": "x", "operations": ["y"], "references": [
            {"engine_model": box.engine_model, "evidence_id": "unknown",
             "manual": MANUAL, "pdf_page": 999, "text": "x"}],
    })
    assert out["status"] == "rejected"


def test_numeric_reference_requires_normative_confirmation(box, monkeypatch):
    monkeypatch.setattr(tools.kb_client, "search", lambda *args, **kwargs: search_result())
    monkeypatch.setattr(tools.kb_client, "quote", lambda payload: {"quote_supported": True,
                                                                      "normative_confirmed": False})
    box.call("search_manual", {"query": "давление масла"})
    out = box.call("create_ticket", {"conclusion": "x", "operations": ["y"], "references": [
        {"engine_model": box.engine_model, "evidence_id": EVIDENCE,
         "manual": MANUAL, "pdf_page": 27, "text": "10 кПа"}]})
    assert out["status"] == "rejected"
    assert any("numeric" in problem for problem in out["problems"])


def test_tool_outside_gate_is_refused(box):
    assert box.call("get_diagnosis", {"vehicle_id": "X", "session_id": "S"}) == {"error": "not_allowed"}


def test_tool_arguments_are_validated_before_dispatch(box, monkeypatch):
    monkeypatch.setattr(box, "_search_manual", lambda **kwargs: pytest.fail("must reject"))
    assert box.call("search_manual", {"query": "oil", "engine_model": "forged"}) == {
        "error": "bad_arguments", "detail": "unexpected argument in arguments"}
    assert box.call("search_manual", {"query": 42}) == {
        "error": "bad_arguments", "detail": "invalid type for query"}


def test_tool_runtime_failure_isolated(box, monkeypatch):
    monkeypatch.setattr(box, "_search_manual", lambda **kwargs: (_ for _ in ()).throw(ValueError("private")))
    assert box.call("search_manual", {"query": "oil"}) == {"error": "tool_failed"}


def test_quote_capture_keeps_only_confirmed_sources(box, monkeypatch):
    monkeypatch.setattr(tools.kb_client, "search", lambda *args, **kwargs: search_result())
    box.call("search_manual", {"query": "давление масла"})
    monkeypatch.setattr(tools.kb_client, "quote", lambda payload: {
        "quote_supported": True, "normative_confirmed": False, "text": "rewritten",
        "manual": "foreign", "pdf_page": 999, "evidence_id": "foreign"})
    quote_args = {"engine_model": box.engine_model, "evidence_id": EVIDENCE,
                  "manual": MANUAL, "pdf_page": 27, "text": EXCERPT}
    assert box.call("mechanic_kb_quote", quote_args)["quote_supported"] is True
    monkeypatch.setattr(tools.kb_client, "quote", lambda payload: {
        "quote_supported": False, "normative_confirmed": False})
    assert box.call("mechanic_kb_quote", {**quote_args, "text": "подмена"})["quote_supported"] is False
    assert box.confirmed_quotes == [{
        "text": EXCERPT, "manual": MANUAL, "pdf_page": 27,
        "evidence_id": EVIDENCE, "normative_confirmed": False,
        "quote_supported": True,
    }]


def test_ticket_registers_verified_references_as_confirmed_quotes(box, monkeypatch):
    monkeypatch.setattr(tools.kb_client, "search", lambda *args, **kwargs: search_result())
    monkeypatch.setattr(tools.kb_client, "quote", valid_quote)
    box.call("search_manual", {"query": "давление масла"})
    out = box.call("create_ticket", {
        "conclusion": "Низкое давление масла", "operations": ["Проверить датчик давления"],
        "references": [reference(box)],
    })
    assert out["status"] == "pending_confirmation"
    assert box.confirmed_quotes == [{
        "text": EXCERPT, "manual": MANUAL, "pdf_page": 27,
        "evidence_id": EVIDENCE, "normative_confirmed": False,
        "quote_supported": True,
    }]

    answer = verify.sanitize_answer(f"Давление низкое: «{EXCERPT}» [[src:{EVIDENCE}]]",
                                    box.confirmed_quotes, box.engine_model)
    assert "цитату не удалось подтвердить" not in answer
    assert "источник не подтверждён" not in answer
    assert answer == f"Давление низкое: «{EXCERPT}» {verify.title_of(MANUAL)}, стр. PDF 27"


def test_rejected_ticket_adds_no_confirmed_quotes(box, monkeypatch):
    monkeypatch.setattr(tools.kb_client, "search", lambda *args, **kwargs: search_result())
    monkeypatch.setattr(tools.kb_client, "quote",
                        lambda payload: {"quote_supported": True, "normative_confirmed": False})
    box.call("search_manual", {"query": "давление масла"})
    out = box.call("create_ticket", {"conclusion": "x", "operations": ["y"],
                                     "references": [reference(box, text="10 кПа")]})
    assert out["status"] == "rejected"
    assert box.confirmed_quotes == []


def test_same_reference_is_registered_once(box, monkeypatch):
    monkeypatch.setattr(tools.kb_client, "search", lambda *args, **kwargs: search_result())
    monkeypatch.setattr(tools.kb_client, "quote", valid_quote)
    box.call("search_manual", {"query": "давление масла"})
    box.call("create_ticket", {"conclusion": "x", "operations": ["y"],
                               "references": [reference(box), reference(box)]})
    # Вторая ссылка того же evidence_id/выдержки/страницы повторно не записывается.
    assert len(box.confirmed_quotes) == 1


def test_ticket_survives_base_failure_while_recording_quotes(box, monkeypatch):
    monkeypatch.setattr(tools.kb_client, "search", lambda *args, **kwargs: search_result())
    box.call("search_manual", {"query": "давление масла"})
    calls = []

    def flaky(payload):
        calls.append(payload)
        if len(calls) > 1:
            raise TimeoutError("база пропала")
        return {"quote_supported": True, "normative_confirmed": False}

    monkeypatch.setattr(tools.kb_client, "quote", flaky)
    out = box.call("create_ticket", {"conclusion": "x", "operations": ["y"],
                                     "references": [reference(box)]})
    assert out["status"] == "pending_confirmation"
    assert box.confirmed_quotes == []
