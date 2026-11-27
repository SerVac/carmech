from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class CorpusVersion(Base):
    __tablename__ = "corpus_versions"
    __table_args__ = (Index("uq_corpus_versions_one_active", "is_active", unique=True, postgresql_where=text("is_active")),)

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    documents: Mapped[list["Document"]] = relationship(back_populates="corpus_version", cascade="all, delete-orphan")


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (UniqueConstraint("corpus_version_id", "manual", name="uq_document_version_manual"),)

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    corpus_version_id: Mapped[UUID] = mapped_column(ForeignKey("corpus_versions.id", ondelete="CASCADE"), index=True)
    manual: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    relative_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    pdf_page_count: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[str] = mapped_column(String(80), nullable=False, default="manual", server_default="manual")
    corpus_version: Mapped[CorpusVersion] = relationship(back_populates="documents")
    pages: Mapped[list["Page"]] = relationship(back_populates="document", cascade="all, delete-orphan")


class DocumentApplicability(Base):
    __tablename__ = "document_applicability"
    __table_args__ = (UniqueConstraint("document_id", "engine_model", name="uq_document_engine"),)

    document_id: Mapped[UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True)
    engine_model: Mapped[str] = mapped_column(String(100), primary_key=True, index=True)


class Page(Base):
    __tablename__ = "pages"
    __table_args__ = (UniqueConstraint("document_id", "pdf_page", name="uq_page_document_number"),)

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    document_id: Mapped[UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    pdf_page: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    search_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    page_kind: Mapped[str] = mapped_column(String(40), nullable=False, default="content", server_default="content")
    extraction_status: Mapped[str] = mapped_column(String(40), nullable=False, default="ok", server_default="ok")
    module_code: Mapped[str | None] = mapped_column(String(100))
    has_continuation: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    continuation_page_id: Mapped[UUID | None] = mapped_column(ForeignKey("pages.id", ondelete="SET NULL"))
    document: Mapped[Document] = relationship(back_populates="pages")
    fragments: Mapped[list["Fragment"]] = relationship(back_populates="page", cascade="all, delete-orphan")
    page_applicability: Mapped[list["PageApplicability"]] = relationship(back_populates="page", cascade="all, delete-orphan")


class PageApplicability(Base):
    __tablename__ = "page_applicability"
    __table_args__ = (UniqueConstraint("page_id", "engine_model", name="uq_page_engine"),)

    page_id: Mapped[UUID] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"), primary_key=True)
    engine_model: Mapped[str] = mapped_column(String(100), primary_key=True, index=True)
    page: Mapped[Page] = relationship(back_populates="page_applicability")


class Fragment(Base):
    __tablename__ = "fragments"
    __table_args__ = (UniqueConstraint("page_id", "ordinal", name="uq_fragment_page_ordinal"),)

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    page_id: Mapped[UUID] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"), index=True)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    search_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    bbox: Mapped[dict | list | None] = mapped_column(JSONB)
    kind: Mapped[str] = mapped_column(String(40), nullable=False, default="paragraph", server_default="paragraph")
    page: Mapped[Page] = relationship(back_populates="fragments")
    fragment_applicability: Mapped[list["FragmentApplicability"]] = relationship(back_populates="fragment", cascade="all, delete-orphan")


class FragmentApplicability(Base):
    __tablename__ = "fragment_applicability"
    __table_args__ = (UniqueConstraint("fragment_id", "engine_model", name="uq_fragment_engine"),)

    fragment_id: Mapped[UUID] = mapped_column(ForeignKey("fragments.id", ondelete="CASCADE"), primary_key=True)
    engine_model: Mapped[str] = mapped_column(String(100), primary_key=True, index=True)
    fragment: Mapped[Fragment] = relationship(back_populates="fragment_applicability")


class VerifiedTableRecord(Base):
    __tablename__ = "verified_table_records"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    page_id: Mapped[UUID] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"), index=True)
    fragment_id: Mapped[UUID | None] = mapped_column(ForeignKey("fragments.id", ondelete="SET NULL"), index=True)
    engine_model: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    node: Mapped[str] = mapped_column(Text, nullable=False)
    row_label: Mapped[str] = mapped_column(Text, nullable=False)
    column_header: Mapped[str] = mapped_column(Text, nullable=False)
    modification: Mapped[str | None] = mapped_column(String(200))
    value_text: Mapped[str] = mapped_column(Text, nullable=False)
    unit: Mapped[str | None] = mapped_column(String(100))
    bbox: Mapped[dict | list | None] = mapped_column(JSONB)
    is_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    source_method: Mapped[str | None] = mapped_column(String(80))
