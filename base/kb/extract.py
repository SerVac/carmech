"""Page-local PDF text and coordinate extraction using PyMuPDF."""

from __future__ import annotations

import re
import unicodedata
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from .catalog import ManualSpec


PAGE_ID_NAMESPACE = uuid.UUID("e9fbfef7-5af3-4a91-8ef9-8da14b4c7f68")
_TOC_PAGES: dict[str, frozenset[int]] = {
    "236-3902150-Б РЭ": frozenset({170, 171}),
    "236.01.01 РК": frozenset({2}),
    "536.3902150 РЭ": frozenset({282, 283}),
    "Двигатели ЗМЗ-5234.10 со сцеплением. Руководство по ремонту": frozenset({135}),
    "Руководство по эксплуатации, техническому обслуживанию и ремонту": frozenset({3, 4}),
}
_MODULE_CODE = re.compile(r"\b(\d{3}-\d{2}-\d{6}-\d{3})\b")
_PAGE_HEADER = re.compile(r"(?im)^\s*(?:руководство по ремонту двигателей ямз-536[^\n]*|стр\.\s*\d+|страница\s+\d+)\s*$")
_END_HYPHEN = re.compile(r"(?<=\w)[\-‐‑–]\s*\n\s*(?=\w)")
_SPACE = re.compile(r"[ \t\u00a0]+")


@dataclass(frozen=True, slots=True)
class ExtractedPage:
    page_id: str
    pdf_page: int
    raw_text: str
    search_text: str
    page_kind: str
    module_code: str | None
    blocks: tuple[dict[str, Any], ...]


@dataclass(frozen=True, slots=True)
class ExtractedFragment:
    fragment_id: str
    page_id: str
    ordinal: int
    text: str
    search_text: str
    bbox: tuple[float, float, float, float] | None


def page_uuid(id_namespace: str, pdf_page: int) -> uuid.UUID:
    return uuid.uuid5(PAGE_ID_NAMESPACE, f"{id_namespace}:{pdf_page}")


def normalize_search_text(text: str) -> str:
    """Build searchable text while keeping raw source text intact elsewhere."""
    text = unicodedata.normalize("NFKC", text)
    text = _END_HYPHEN.sub("", text)
    text = _PAGE_HEADER.sub(" ", text)
    return " ".join(_SPACE.sub(" ", text).split())


def _extract_blocks(page: Any) -> tuple[dict[str, Any], ...]:
    blocks: list[dict[str, Any]] = []
    for block in page.get_text("dict").get("blocks", []):
        if block.get("type") != 0:
            continue
        lines: list[str] = []
        for line in block.get("lines", []):
            line_text = "".join(span.get("text", "") for span in line.get("spans", []))
            if line_text.strip():
                lines.append(line_text)
        text = "\n".join(lines).strip()
        if text:
            blocks.append({"text": text, "bbox": tuple(float(n) for n in block["bbox"])})
    return tuple(blocks)


def extract_pdf(
    path: Path,
    spec: ManualSpec,
    *,
    id_namespace: str | None = None,
) -> tuple[ExtractedPage, ...]:
    """Extract pages in physical file order (one-based) and retain text block boxes.

    OCR is intentionally not applied. The measured short or empty pages in this
    corpus are title, note, or diagram sheets; OCR of their callouts is not reliable.
    """
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz  # type: ignore[no-redef]  # PyMuPDF's legacy import alias
        except ImportError as exc:  # pragma: no cover - depends on runtime packaging
            raise RuntimeError("PDF extraction requires PyMuPDF (install pymupdf)") from exc

    pages: list[ExtractedPage] = []
    with fitz.open(path) as pdf:
        if pdf.page_count != spec.page_count:
            raise ValueError(f"page-count mismatch for {spec.filename}: expected {spec.page_count}, got {pdf.page_count}")
        for index, page in enumerate(pdf, start=1):
            raw_text = page.get_text("text") or ""
            blocks = _extract_blocks(page)
            search_text = normalize_search_text(raw_text)
            module_match = _MODULE_CODE.search(raw_text)
            page_id = str(page_uuid(id_namespace or spec.sha256, index))
            pages.append(ExtractedPage(
                page_id=page_id,
                pdf_page=index,
                raw_text=raw_text,
                search_text=search_text,
                page_kind="toc" if index in _TOC_PAGES.get(spec.manual, frozenset()) else "body",
                module_code=module_match.group(1) if module_match else None,
                blocks=blocks,
            ))
    return tuple(pages)


def find_source_bboxes(
    path: Path,
    targets: tuple[tuple[int, str], ...],
) -> dict[tuple[int, str], tuple[float, float, float, float]]:
    """Return exact PDF-space rectangles for curated text-layer evidence phrases."""
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz  # type: ignore[no-redef]  # PyMuPDF's legacy import alias
        except ImportError as exc:  # pragma: no cover - depends on runtime packaging
            raise RuntimeError("PDF extraction requires PyMuPDF (install pymupdf)") from exc

    result: dict[tuple[int, str], tuple[float, float, float, float]] = {}
    with fitz.open(path) as pdf:
        for page_number, phrase in targets:
            if not 1 <= page_number <= pdf.page_count:
                raise ValueError(f"source page out of range in {path.name}: {page_number}")
            rects = pdf[page_number - 1].search_for(phrase)
            if not rects:
                raise ValueError(f"curated evidence phrase not found in {path.name} page {page_number}: {phrase}")
            result[(page_number, phrase)] = (
                min(rect.x0 for rect in rects),
                min(rect.y0 for rect in rects),
                max(rect.x1 for rect in rects),
                max(rect.y1 for rect in rects),
            )
    return result


def find_table_cell_bbox(
    path: Path,
    page_number: int,
    *,
    table_index: int,
    row_index: int,
    column_index: int,
    expected_header: str,
    expected_row_label: str,
    expected_value: str,
) -> tuple[float, float, float, float]:
    """Validate a curated table cell and return its PDF-space rectangle."""
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz  # type: ignore[no-redef]  # PyMuPDF's legacy import alias
        except ImportError as exc:  # pragma: no cover - depends on runtime packaging
            raise RuntimeError("PDF table extraction requires PyMuPDF (install pymupdf)") from exc

    with fitz.open(path) as pdf:
        if not 1 <= page_number <= pdf.page_count:
            raise ValueError(f"source page out of range in {path.name}: {page_number}")
        tables = pdf[page_number - 1].find_tables().tables
        if table_index >= len(tables):
            raise ValueError(f"table {table_index} not found in {path.name} page {page_number}")
        table = tables[table_index]
        rows = table.extract()
        if not rows or not rows[0] or column_index >= len(rows[0]) or row_index >= len(rows):
            raise ValueError(f"table cell index out of range in {path.name} page {page_number}")
        if normalize_search_text(rows[0][column_index] or "") != normalize_search_text(expected_header):
            raise ValueError(f"table column header changed in {path.name} page {page_number}")
        if normalize_search_text(rows[row_index][0] or "") != normalize_search_text(expected_row_label):
            raise ValueError(f"table row label changed in {path.name} page {page_number}")
        if normalize_search_text(expected_value) not in normalize_search_text(rows[row_index][column_index] or ""):
            raise ValueError(f"table cell value changed in {path.name} page {page_number}")
        cell_index = row_index * len(rows[0]) + column_index
        cell = table.cells[cell_index]
        if not cell:
            raise ValueError(f"table cell has no coordinate box in {path.name} page {page_number}")
        return tuple(float(value) for value in cell)


def _block_paragraphs(block: dict[str, Any]) -> Iterator[tuple[str, tuple[float, float, float, float]]]:
    # A text block is normally one column/paragraph in PyMuPDF's layout tree.
    # Keep blank-line-separated paragraphs distinct and do not cross its page.
    for paragraph in re.split(r"\n\s*\n", block["text"]):
        text = paragraph.strip()
        if text:
            yield text, block["bbox"]


def split_page_fragments(page: ExtractedPage, max_chars: int = 1400) -> tuple[ExtractedFragment, ...]:
    """Create stable page-local fragments; section headings stay with their text.

    PyMuPDF block boundaries preserve layout order. Oversize blocks are split at
    sentence/line boundaries, with an overlap-free deterministic fallback.
    """
    if max_chars < 200:
        raise ValueError("max_chars must be at least 200")
    pieces: list[tuple[str, tuple[float, float, float, float] | None]] = []
    for block in page.blocks:
        for paragraph, bbox in _block_paragraphs(block):
            if len(paragraph) <= max_chars:
                pieces.append((paragraph, bbox))
                continue
            remaining = paragraph
            while len(remaining) > max_chars:
                limit = remaining.rfind(" ", 0, max_chars + 1)
                if limit < max_chars // 2:
                    limit = max_chars
                pieces.append((remaining[:limit].strip(), bbox))
                remaining = remaining[limit:].strip()
            if remaining:
                pieces.append((remaining, bbox))

    # Empty illustration/title pages are still represented as pages but have no
    # searchable fragments. Never synthesize a citation from a page number alone.
    fragments: list[ExtractedFragment] = []
    section_heading = ""
    for ordinal, (text, bbox) in enumerate(pieces):
        # Carry a compact heading forward to the next paragraph on this page.
        if len(text) < 160 and (text.isupper() or re.match(r"^\s*\d+(?:\.\d+)*\s+\S", text)):
            section_heading = text
        indexed = text if not section_heading or text == section_heading else f"{section_heading}\n{text}"
        fragment_id = str(uuid.uuid5(PAGE_ID_NAMESPACE, f"{page.page_id}:{ordinal}:{text}"))
        fragments.append(ExtractedFragment(
            fragment_id=fragment_id,
            page_id=page.page_id,
            ordinal=ordinal,
            text=text,
            search_text=normalize_search_text(indexed),
            bbox=bbox,
        ))
    return tuple(fragments)

