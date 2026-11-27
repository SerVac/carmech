"""Validate model-provided references against current search evidence and base."""

import re

from . import kb_client


def _normalized_text(value: str) -> str:
    """Collapse whitespace only; punctuation and words must still match exactly."""
    return " ".join(value.split())


def _has_numeric_value(text: str, engine_model: str | None = None) -> bool:
    """Detect standalone numeric values, ignoring digits embedded in model IDs."""
    candidate = text
    if engine_model:
        candidate = re.sub(re.escape(engine_model), " ", candidate, flags=re.IGNORECASE)
    return re.search(r"(?<!\w)\d+(?:[.,]\d+)?(?!\w)", candidate) is not None


def filter_confirmed_quotes(answer_text: str, confirmed_quotes: list[dict] | None) -> list[dict]:
    """Keep only citations that were verified in this turn and quoted in its answer.

    The base is the authority on quote support. This final check prevents an old
    confirmation, a failed confirmation, or a quote omitted from the answer from
    being presented as a citation for the current response.
    """
    answer = _normalized_text(answer_text or "")
    safe: list[dict] = []
    seen: set[tuple[str, str, int | None]] = set()
    for quote in confirmed_quotes or []:
        if quote.get("quote_supported") is not True:
            continue
        text = quote.get("text")
        manual = quote.get("manual")
        page = quote.get("pdf_page")
        if not isinstance(text, str) or not text.strip() or not isinstance(manual, str) or not manual.strip():
            continue
        if not isinstance(page, int) or isinstance(page, bool):
            continue
        if _normalized_text(text) not in answer:
            continue
        key = (_normalized_text(text), manual, page)
        if key in seen:
            continue
        seen.add(key)
        safe.append({
            "quote_supported": True,
            "text": text,
            "manual": manual,
            "pdf_page": page,
            "evidence_id": quote.get("evidence_id"),
            "normative_confirmed": quote.get("normative_confirmed") is True,
        })
    return safe


def sanitize_answer(answer_text: str, confirmed_quotes: list[dict] | None,
                    engine_model: str | None = None) -> str:
    """Replace unsupported guillemet citations with a clear verification notice.

    Agent prose uses guillemets only for literal manual excerpts. A quoted
    excerpt must match a successful verification from this turn. If it contains
    a numeric value, base must also confirm that value as normative.
    """
    verified: set[str] = set()
    for quote in confirmed_quotes or []:
        if quote.get("quote_supported") is not True:
            continue
        text = quote.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        if (_has_numeric_value(text, engine_model)
                and quote.get("normative_confirmed") is not True):
            continue
        verified.add(_normalized_text(text))

    def replace(match: re.Match) -> str:
        excerpt = match.group(1)
        if _normalized_text(excerpt) in verified:
            return match.group(0)
        return "(цитату не удалось подтвердить)"

    return re.sub(r"«([^»]*)»", replace, answer_text or "")


def verify_reference(reference: dict, evidence: dict, engine_model: str) -> dict:
    """Return the base quote result, refusing evidence outside this check."""
    if reference.get("engine_model", engine_model) != engine_model:
        return {"quote_supported": False, "normative_confirmed": False,
                "reason": "engine_model_mismatch"}
    evidence_id = reference.get("evidence_id")
    if not evidence_id or evidence_id not in evidence:
        return {"quote_supported": False, "normative_confirmed": False,
                "reason": "evidence_not_from_this_check"}
    source = evidence[evidence_id]
    manual = reference.get("manual")
    pdf_page = reference.get("pdf_page", reference.get("page"))
    if manual != source["manual"] or pdf_page != source["pdf_page"]:
        return {"quote_supported": False, "normative_confirmed": False,
                "reason": "evidence_source_mismatch"}
    payload = {
        "engine_model": engine_model,
        "evidence_id": evidence_id,
        "text": reference.get("text", ""),
        "manual": manual,
        "pdf_page": pdf_page,
    }
    for field in ("fragment_id", "node", "row_label", "column_header", "modification"):
        if reference.get(field) is not None:
            payload[field] = reference[field]
    return kb_client.quote(payload)


def problems(draft: dict, evidence: dict, engine_model: str) -> list[str]:
    found: list[str] = []
    if not draft.get("operations"):
        found.append("empty operations")
    if not draft.get("conclusion"):
        found.append("empty conclusion")
    references = draft.get("references") or []
    if not references:
        found.append("no sources")
    for reference in references:
        try:
            result = verify_reference(reference, evidence, engine_model)
        except (ConnectionError, TimeoutError, RuntimeError) as exc:
            found.append(f"quote verification unavailable: {exc}")
            continue
        if result.get("quote_supported") is not True:
            found.append("quote or source not verified")
        if (result.get("normative_confirmed") is not True
                and _has_numeric_value(reference.get("text", ""), engine_model)):
            found.append("numeric value not confirmed")
    return found
