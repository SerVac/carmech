"""Validate model-provided references against current search evidence and base."""

import json
import re
from bisect import bisect_right
from functools import lru_cache

from . import kb_client
from .config import DATA


@lru_cache
def _titles() -> dict[str, str]:
    """Manual key to title map; a missing or broken file is simply empty."""
    try:
        titles = json.loads((DATA / "manuals.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(titles, dict):
        return {}
    return {key: value for key, value in titles.items() if isinstance(value, str)}


def title_of(manual: str) -> str:
    """Full document title for a base manual key; unknown key names itself."""
    return _titles().get(manual, manual)


def _normalized_text(value: str) -> str:
    """Collapse whitespace only; punctuation and words must still match exactly."""
    return " ".join(value.split())


def _has_numeric_value(text: str, engine_model: str | None = None) -> bool:
    """Detect standalone numeric values, ignoring digits embedded in model IDs."""
    candidate = text
    if engine_model:
        candidate = re.sub(re.escape(engine_model), " ", candidate, flags=re.IGNORECASE)
    # Номер раздела — от трёх уровней (6.4.2): два и более разделителя. Один разделитель
    # оставляем числом, иначе норматив "0.25 мм" пройдёт неподтверждённым.
    candidate = re.sub(r"\b\d+(?:\.\d+){2,}\b", " ", candidate)
    candidate = re.sub(r"^\s*\d+[.)]\s", " ", candidate)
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
            "title": title_of(manual),
            "pdf_page": page,
            "evidence_id": quote.get("evidence_id"),
            "normative_confirmed": quote.get("normative_confirmed") is True,
        })
    return safe


# Anchored on the separator, never on the whitespace before it: a leading \s*
# makes the engine eat and give back every space run at every position.
_PAGE_MARK = re.compile(
    r"(?:[,;]|[–—-])\s*(?:стр(?:аница)?\.?|с\.)\s*(?:PDF\s*)?"
    r"(\d+(?:\s*(?:[–—\-]|и)\s*\d+)*)",
    re.IGNORECASE)
_SOURCE_MARKER = re.compile(r"\[\[\s*src\s*:\s*([^\]]+)\]\]", re.IGNORECASE)
_PAGE_MENTION = re.compile(
    r"(?<![^\W\d_])(?:стр(?:аница)?\.?|с\.)\s*(?:PDF\s*)?"
    r"(\d+(?:\s*(?:[–—\-]|и)\s*\d+)*)",
    re.IGNORECASE)
_SEPARATORS = " \t,;:—–-."

_NAME_LIMIT = 200
_DOCUMENT_WORDS = re.compile(r"руководство|инструкция|справочник|каталог|пособие",
                             re.IGNORECASE)
_DOCUMENT_ABBREVIATIONS = re.compile(r"\b(?:ПАО|ОАО|ООО|ЗАО)\b")
_DOCUMENT_TOKENS = re.compile(r"\b(?:РЭ|РК)\b")
_NAME_BOUNDARIES = ".,;:()«»\n\t"


@lru_cache
def _designations() -> tuple[str, ...]:
    """Designations from manuals.json keys: tokens that carry digits."""
    tokens = set()
    for manual in _titles():
        for token in re.split(r"[\s,]+", manual):
            if len(token) >= 3 and any(char.isdigit() for char in token):
                tokens.add(token.casefold())
    return tuple(sorted(tokens))


@lru_cache
def _name_vocabulary() -> frozenset[str]:
    """Words a document name may be built from: manuals keys and titles."""
    words = {"руководство", "инструкция", "справочник", "каталог", "пособие",
             "пао", "оао", "ооо", "зао", "рэ", "рк"}
    for manual in _titles():
        words.update(word.casefold() for word in re.split(r"\s+", manual) if word)
        words.update(word.casefold() for word in re.split(r"\s+", title_of(manual)) if word)
    return frozenset(words)


def _page_numbers(token: str) -> set[int]:
    return {int(number) for number in re.findall(r"\d+", token)}


def _paren_pairs(text: str) -> list[tuple[int, int]]:
    """Balanced "(" ... ")" pairs, ordered by opening position.

    Working on pairs instead of scanning left for an opener means a reference
    can never swallow prose that sits outside its own bracket.
    """
    pairs: list[tuple[int, int]] = []
    stack: list[int] = []
    for index, char in enumerate(text):
        if char == "(":
            stack.append(index)
        elif char == ")" and stack:
            pairs.append((stack.pop(), index))
    pairs.sort()
    return pairs


def _bare_name_start(text: str, stop: int) -> int:
    """Start of an unbracketed document name before a reference tail.

    Only words of the manuals vocabulary are taken from the left, so prose
    before the reference ("Зазор ПАО, стр. 1") keeps its own words.
    """
    index = stop
    limit = max(0, stop - _NAME_LIMIT)
    while index > limit and text[index - 1] not in _NAME_BOUNDARIES:
        index -= 1
    words = [(match.start() + index, match.group())
             for match in re.finditer(r"\S+", text[index:stop])]
    if not words:
        return index
    start = words[-1][0]
    for position, word in reversed(words[:-1]):
        if word.casefold().strip(".,;:()«»") not in _name_vocabulary():
            break
        start = position
    return start


def _looks_like_document(name: str, known_names: set[str]) -> bool:
    """True when a reference name names a document rather than a quantity."""
    lowered = name.casefold()
    if _normalized_text(name) in known_names:
        return True
    if any(token in lowered for token in _designations()):
        return True
    if _DOCUMENT_WORDS.search(name) or _DOCUMENT_ABBREVIATIONS.search(name):
        return True
    return _DOCUMENT_TOKENS.search(name) is not None


def sanitize_answer(answer_text: str, confirmed_quotes: list[dict] | None,
                    engine_model: str | None = None) -> str:
    """Replace unsupported guillemet citations with a clear verification notice.

    Agent prose uses guillemets only for literal manual excerpts. A quoted
    excerpt must match a successful verification from this turn. If it contains
    a numeric value, base must also confirm that value as normative.

    Document names are never taken from the model: a bracketed reference must
    name a source confirmed in this turn, and [[src:...]] markers are rendered
    by the server as the full title and PDF page.
    """
    confirmed = [quote for quote in confirmed_quotes or []
                 if quote.get("quote_supported") is True]
    verified: set[str] = set()
    confirmed_pages: dict[str, set[int]] = {}
    document_names: set[str] = set()
    for quote in confirmed:
        text = quote.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        manual = quote.get("manual")
        page = quote.get("pdf_page")
        if isinstance(manual, str) and manual.strip():
            names = (_normalized_text(manual), _normalized_text(title_of(manual)))
            document_names.update(names)
            if isinstance(page, int) and not isinstance(page, bool):
                for name in names:
                    confirmed_pages.setdefault(name, set()).add(page)
        if (_has_numeric_value(text, engine_model)
                and quote.get("normative_confirmed") is not True):
            continue
        verified.add(_normalized_text(text))

    def replace(match: re.Match) -> str:
        excerpt = match.group(1)
        if _normalized_text(excerpt) in verified:
            return match.group(0)
        return "(цитату не удалось подтвердить)"

    def reference_allowed(name: str, pages: set[int]) -> bool:
        """True when the name was confirmed in this turn and covers these pages."""
        return name in confirmed_pages and pages <= confirmed_pages[name]

    def unsupported_name(name: str, pages: set[int]) -> bool:
        """True when a reference name names a document this turn did not confirm."""
        # shortcut: recognition is deliberately narrow. Only "стр."/"страница"/"с."
        # tails are seen ("page 1" is not), a bare unbracketed name counts only when
        # its words are in the manuals vocabulary, and a name longer than
        # _NAME_LIMIT is read as prose, which silently turns the check off for it.
        if not name or len(name) > _NAME_LIMIT:
            return False
        return (not reference_allowed(name, pages)
                and _looks_like_document(name, document_names))

    def bracket_unsupported(start: int, end: int) -> bool:
        """True when one bracket holds any unsupported document reference.

        References inside a bracket share it, so the bracket is replaced once as
        a whole instead of once per reference: that is what kept plates doubling
        and slices overlapping.
        """
        # Source markers are rendered later; their literal text must not take
        # part in the name comparison it is not part of.
        inner = _SOURCE_MARKER.sub("", text[start + 1:end])
        for mention in _PAGE_MENTION.finditer(inner):
            pages = _page_numbers(mention.group(1))
            head = inner[:mention.start()]
            segment = head[head.rfind(";") + 1:]
            if not segment.strip(_SEPARATORS):
                segment = head
            tail = inner[mention.end():].split(";", 1)[0]
            for part in (segment, tail):
                if unsupported_name(_normalized_text(part.strip(_SEPARATORS)), pages):
                    return True
        return False

    def bare_span(match: re.Match) -> tuple[int, int] | None:
        """Span of an unsupported reference outside any bracket."""
        start = _bare_name_start(text, match.start())
        name = _normalized_text(text[start:match.start()])
        if not unsupported_name(name, _page_numbers(match.group(1))):
            return None
        return start, match.end()

    def replace_marker(match: re.Match) -> str:
        evidence_id = match.group(1).strip()
        for quote in confirmed:
            if quote.get("evidence_id") != evidence_id:
                continue
            text = quote.get("text")
            manual = quote.get("manual")
            page = quote.get("pdf_page")
            if not isinstance(text, str) or not isinstance(manual, str) or not manual.strip():
                continue
            if not isinstance(page, int) or isinstance(page, bool):
                continue
            if (_has_numeric_value(text, engine_model)
                    and quote.get("normative_confirmed") is not True):
                continue
            return f"{title_of(manual)}, стр. PDF {page}"
        return "(источник не подтверждён)"

    text = re.sub(r"«([^»]*)»", replace, answer_text or "")
    # _paren_pairs sorts by opening position, so an outer bracket always comes
    # before the brackets nested in it: skip those and the inner text of every
    # pair is scanned at most once.
    brackets: list[tuple[int, int]] = []
    reached = 0
    for start, end in _paren_pairs(text):
        if start < reached:
            continue
        reached = end + 1
        if bracket_unsupported(start, end):
            brackets.append((start, end + 1))
    bracket_starts = [start for start, _ in brackets]
    spans: list[tuple[int, int]] = list(brackets)
    for match in _PAGE_MARK.finditer(text):
        index = bisect_right(bracket_starts, match.start()) - 1
        if index >= 0 and match.start() < brackets[index][1]:
            continue
        span = bare_span(match)
        if span is not None:
            spans.append(span)
    spans.sort()
    pieces: list[str] = []
    position = 0
    for start, end in spans:
        if start < position:
            # One replacement per region: a nested or neighbouring span is
            # already covered, so the text position can only move forward.
            continue
        pieces.append(text[position:start])
        pieces.append("(источник не подтверждён)")
        position = end
    pieces.append(text[position:])
    return _SOURCE_MARKER.sub(replace_marker, "".join(pieces))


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
