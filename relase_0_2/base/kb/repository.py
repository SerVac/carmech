"""Small persistence helpers shared by the importer and API layers."""

from collections.abc import Iterable
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from kb.models import CorpusVersion, Document, Fragment, Page


def get_or_create_corpus_version(session: Session, name: str) -> CorpusVersion:
    version = session.scalar(select(CorpusVersion).where(CorpusVersion.name == name))
    if version is None:
        version = CorpusVersion(name=name)
        session.add(version)
        session.flush()
    return version


def upsert_document(
    session: Session,
    *,
    corpus_version_id: UUID,
    manual: str,
    relative_path: str,
    sha256: str,
    pdf_page_count: int,
    role: str = "manual",
) -> Document:
    document = session.scalar(
        select(Document).where(
            Document.corpus_version_id == corpus_version_id,
            Document.manual == manual,
        )
    )
    if document is None:
        document = Document(
            corpus_version_id=corpus_version_id,
            manual=manual,
            relative_path=relative_path,
            sha256=sha256,
            pdf_page_count=pdf_page_count,
            role=role,
        )
        session.add(document)
    else:
        document.relative_path = relative_path
        document.sha256 = sha256
        document.pdf_page_count = pdf_page_count
        document.role = role
    session.flush()
    return document


def replace_document_pages(
    session: Session,
    document_id: UUID,
    pages: Iterable[Page],
) -> None:
    """Replace imported pages atomically; callers provide stable page and fragment UUIDs."""
    rows = list(pages)
    session.execute(delete(Page).where(Page.document_id == document_id))
    continuations = [(page, page.continuation_page_id) for page in rows]
    # Forward page links may point to a later row in this same import. Insert the
    # pages before restoring those references so PostgreSQL's immediate FK checks pass.
    for page, _ in continuations:
        page.continuation_page_id = None
    session.add_all(rows)
    session.flush()
    for page, continuation_id in continuations:
        page.continuation_page_id = continuation_id
    session.flush()


def get_active_corpus_version(session: Session) -> CorpusVersion | None:
    return session.scalar(select(CorpusVersion).where(CorpusVersion.is_active.is_(True)))


def activate_corpus_version(session: Session, version_id: UUID) -> CorpusVersion:
    """Atomically mark exactly one corpus revision active within the caller's transaction."""
    versions = session.scalars(select(CorpusVersion)).all()
    target = next((version for version in versions if version.id == version_id), None)
    if target is None:
        raise LookupError(f"Unknown corpus version: {version_id}")
    for version in versions:
        if version.is_active:
            version.is_active = False
    session.flush()
    target.is_active = True
    session.flush()
    return target


def get_fragment(session: Session, fragment_id: UUID) -> Fragment | None:
    return session.get(Fragment, fragment_id)
