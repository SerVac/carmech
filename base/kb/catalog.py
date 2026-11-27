"""Authoritative metadata for the six source PDFs."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path


CATALOG_PATH = Path(__file__).with_name("catalog_data.json")
DEFAULT_PDF_DIR = Path("doc") / "база-знаний"


@dataclass(frozen=True, slots=True)
class ManualSpec:
    filename: str
    manual: str
    engine_models: tuple[str, ...]
    page_count: int
    sha256: str
    printed_page_offset: int | None
    role: str


def load_catalog(path: Path = CATALOG_PATH) -> tuple[ManualSpec, ...]:
    """Load the checked-in six-document catalog."""
    data = json.loads(path.read_text(encoding="utf-8"))
    specs = tuple(
        ManualSpec(
            filename=item["filename"],
            manual=item["manual"],
            engine_models=tuple(item["engine_models"]),
            page_count=int(item["page_count"]),
            sha256=item["sha256"].lower(),
            printed_page_offset=item["printed_page_offset"],
            role=item["role"],
        )
        for item in data
    )
    if len(specs) != 6:
        raise ValueError(f"catalog must contain exactly 6 manuals, got {len(specs)}")
    filenames = [item.filename for item in specs]
    manuals = [item.manual for item in specs]
    if len(set(filenames)) != len(filenames) or len(set(manuals)) != len(manuals):
        raise ValueError("catalog filenames and manual labels must be unique")
    if sum(item.page_count for item in specs) != 1743:
        raise ValueError("catalog page counts do not match the verified 1743-page corpus")
    return specs


def resolve_catalog(pdf_dir: Path, specs: tuple[ManualSpec, ...] | None = None) -> tuple[tuple[ManualSpec, Path], ...]:
    """Resolve every source and verify presence, checksum, and the exact corpus set."""
    specs = specs or load_catalog()
    if not pdf_dir.is_dir():
        raise FileNotFoundError(f"PDF directory does not exist: {pdf_dir}")
    expected = {item.filename for item in specs}
    actual = {path.name for path in pdf_dir.glob("*.pdf") if path.is_file()}
    if actual != expected:
        missing, unexpected = sorted(expected - actual), sorted(actual - expected)
        raise ValueError(f"PDF catalog mismatch; missing={missing}, unexpected={unexpected}")
    resolved: list[tuple[ManualSpec, Path]] = []
    for spec in specs:
        path = pdf_dir / spec.filename
        with path.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        if digest != spec.sha256:
            raise ValueError(f"SHA-256 mismatch for {spec.filename}: expected {spec.sha256}, got {digest}")
        resolved.append((spec, path))
    return tuple(resolved)

