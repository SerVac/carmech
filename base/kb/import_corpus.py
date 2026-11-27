"""Idempotently import the checked-in six-PDF corpus into PostgreSQL."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path
from uuid import UUID, uuid5

from sqlalchemy import delete
from sqlalchemy.orm import Session

from kb.catalog import DEFAULT_PDF_DIR, ManualSpec, load_catalog, resolve_catalog
from kb.db import SessionLocal
from kb.extract import (
    extract_pdf,
    find_source_bboxes,
    find_table_cell_bbox,
    normalize_search_text,
    split_page_fragments,
)
from kb.models import (
    DocumentApplicability,
    Fragment,
    FragmentApplicability,
    Page,
    PageApplicability,
    VerifiedTableRecord,
)
from kb.repository import get_or_create_corpus_version, replace_document_pages, upsert_document


_RECORD_NAMESPACE = UUID("a5e82127-8aed-46de-8d71-204f6d96029e")
_VERIFIED_RECORDS_PATH = Path(__file__).with_name("data") / "verified_table_records.json"


def _import_verified_records(
    session: Session,
    version_id: UUID,
    docs: dict[str, tuple[ManualSpec, Path]],
    pages_by_key: dict[tuple[str, int], Page],
    fragments_by_page: dict[UUID, list[Fragment]],
) -> int:
    specs = json.loads(_VERIFIED_RECORDS_PATH.read_text(encoding="utf-8"))
    grouped: dict[str, list[dict]] = defaultdict(list)
    for item in specs:
        manual = item["manual"]
        if manual not in docs:
            raise ValueError(f"verified record references unknown manual: {manual}")
        if item["engine_model"] not in docs[manual][0].engine_models:
            raise ValueError(f"verified record engine is not applicable to {manual}: {item['engine_model']}")
        grouped[manual].append(item)

    records: list[VerifiedTableRecord] = []
    imported_page_ids: list[UUID] = []
    for manual, items in grouped.items():
        _, path = docs[manual]
        targets = tuple((int(item["pdf_page"]), item["source_phrase"]) for item in items)
        bboxes = find_source_bboxes(path, targets)
        for item in items:
            page_number = int(item["pdf_page"])
            page = pages_by_key.get((manual, page_number))
            if page is None:
                raise ValueError(f"verified record page not imported: {manual} page {page_number}")
            normalized_phrase = normalize_search_text(item["source_phrase"])
            if normalized_phrase not in normalize_search_text(page.raw_text):
                raise ValueError(f"verified phrase not in extracted page: {manual} page {page_number}")
            fragment = next((
                candidate for candidate in fragments_by_page.get(page.id, [])
                if normalized_phrase in normalize_search_text(candidate.text)
            ), None)
            bbox = bboxes[(page_number, item["source_phrase"])]
            table_cell = item.get("table_cell")
            if table_cell:
                bbox = find_table_cell_bbox(
                    path,
                    page_number,
                    table_index=int(table_cell["table_index"]),
                    row_index=int(table_cell["row_index"]),
                    column_index=int(table_cell["column_index"]),
                    expected_header=item["column_header"],
                    expected_row_label=item["row_label"],
                    expected_value=item["source_phrase"],
                )
            stable_key = ":".join(str(item[field]) for field in (
                "manual", "pdf_page", "engine_model", "node", "row_label", "column_header", "modification"
            ))
            records.append(VerifiedTableRecord(
                id=uuid5(_RECORD_NAMESPACE, f"{version_id}:{stable_key}"),
                page_id=page.id,
                fragment_id=fragment.id if fragment else None,
                engine_model=item["engine_model"],
                node=item["node"],
                row_label=item["row_label"],
                column_header=item["column_header"],
                modification=item.get("modification"),
                value_text=item["value_text"],
                unit=item.get("unit"),
                bbox=list(bbox),
                is_verified=True,
                source_method=item["source_method"],
            ))
            imported_page_ids.append(page.id)

    # Re-import replaces this version's curated evidence set atomically, including
    # deletions/edits to the checked-in fixture, while old corpus versions remain.
    if imported_page_ids:
        session.execute(delete(VerifiedTableRecord).where(VerifiedTableRecord.page_id.in_(set(imported_page_ids))))
    session.add_all(records)
    session.flush()
    return len(records)


def corpus_version_name(specs_and_paths: tuple[tuple[ManualSpec, Path], ...]) -> str:
    catalog = "\n".join(
        json.dumps({
            "filename": spec.filename,
            "manual": spec.manual,
            "engine_models": spec.engine_models,
            "page_count": spec.page_count,
            "sha256": spec.sha256,
            "printed_page_offset": spec.printed_page_offset,
            "role": spec.role,
        }, ensure_ascii=False, sort_keys=True)
        for spec, _ in specs_and_paths
    )
    records_digest = hashlib.sha256(_VERIFIED_RECORDS_PATH.read_bytes()).hexdigest()
    catalog += f"\nverified-records:{records_digest}"
    return f"corpus-{hashlib.sha256(catalog.encode('utf-8')).hexdigest()[:16]}"


def import_corpus(session: Session, pdf_dir: Path, *, revision_tag: str | None = None) -> str:
    """Validate the exact source set and import all six manuals atomically.

    A failed extraction/insert rolls back the full new run. Re-importing unchanged
    PDFs uses the same version name, document rows, page UUIDs, and fragment UUIDs.
    """
    pairs = resolve_catalog(pdf_dir, load_catalog())
    version_name = corpus_version_name(pairs)
    if revision_tag:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,31}", revision_tag):
            raise ValueError("revision tag must be 1-32 lowercase letters, digits, or hyphens")
        version_name = f"{version_name}-{revision_tag}"
    version = get_or_create_corpus_version(session, version_name)
    docs = {spec.manual: (spec, path) for spec, path in pairs}
    pages_by_key: dict[tuple[str, int], Page] = {}
    fragments_by_page: dict[UUID, list[Fragment]] = {}
    for spec, path in pairs:
        doc = upsert_document(
            session,
            corpus_version_id=version.id,
            manual=spec.manual,
            relative_path=path.as_posix(),
            sha256=spec.sha256,
            pdf_page_count=spec.page_count,
            role=spec.role,
        )
        session.execute(delete(DocumentApplicability).where(DocumentApplicability.document_id == doc.id))
        session.add_all([
            DocumentApplicability(document_id=doc.id, engine_model=model)
            for model in spec.engine_models
        ])
        pages_data = extract_pdf(path, spec, id_namespace=f"{version.id}:{spec.sha256}")
        pages: list[Page] = []
        page_applicabilities: list[PageApplicability] = []
        fragments: list[Fragment] = []
        fragment_applicabilities: list[FragmentApplicability] = []
        for index, extracted in enumerate(pages_data):
            next_page = pages_data[index + 1] if index + 1 < len(pages_data) else None
            continuation = bool(
                extracted.module_code
                and next_page
                and next_page.module_code == extracted.module_code
            )
            page = Page(
                id=UUID(extracted.page_id),
                document_id=doc.id,
                pdf_page=extracted.pdf_page,
                raw_text=extracted.raw_text,
                search_text=extracted.search_text,
                page_kind=extracted.page_kind,
                extraction_status="ok" if extracted.search_text else "empty",
                module_code=extracted.module_code,
                has_continuation=continuation,
            )
            page_applicabilities.extend(
                PageApplicability(page_id=page.id, engine_model=model)
                for model in spec.engine_models
            )
            for fragment in split_page_fragments(extracted):
                fragment_row = Fragment(
                    id=UUID(fragment.fragment_id),
                    page_id=UUID(fragment.page_id),
                    ordinal=fragment.ordinal,
                    text=fragment.text,
                    search_text=fragment.search_text,
                    bbox=list(fragment.bbox) if fragment.bbox else None,
                    kind="paragraph",
                )
                fragments.append(fragment_row)
                fragment_applicabilities.extend(
                    FragmentApplicability(fragment_id=fragment_row.id, engine_model=model)
                    for model in spec.engine_models
                )
            pages.append(page)
            pages_by_key[(spec.manual, page.pdf_page)] = page
            fragments_by_page[page.id] = [
                fragment for fragment in fragments if fragment.page_id == page.id
            ]
        # delete+insert is inside the surrounding transaction. Deterministic UUIDs
        # preserve identities across retries and update changed text on new revisions.
        replace_document_pages(session, doc.id, pages)
        for index, page in enumerate(pages):
            if page.has_continuation:
                page.continuation_page_id = pages[index + 1].id
        session.flush()
        session.add_all(page_applicabilities)
        session.add_all(fragments)
        session.add_all(fragment_applicabilities)
        session.flush()
    _import_verified_records(session, version.id, docs, pages_by_key, fragments_by_page)
    return version.name


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf-dir", type=Path, default=DEFAULT_PDF_DIR)
    parser.add_argument("--revision-tag", help="create an explicitly named inactive revision")
    args = parser.parse_args()
    with SessionLocal() as session:
        with session.begin():
            version_name = import_corpus(session, args.pdf_dir, revision_tag=args.revision_tag)
    print(f"Imported corpus version {version_name}")


if __name__ == "__main__":
    main()

