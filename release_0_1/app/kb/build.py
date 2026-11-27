"""Сборка pages.json из PDF. Нужны сами файлы руководств."""

import json
from pathlib import Path

from pypdf import PdfReader

from .index import PageIndex


def build(pdf_paths: dict[str, Path], out: Path) -> int:
    pages = []
    for manual, path in pdf_paths.items():
        reader = PdfReader(str(path))
        for number, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            if text:
                pages.append({"manual": manual, "page": number, "text": text})
    out.write_text(json.dumps(pages, ensure_ascii=False), encoding="utf-8")
    return len(pages)


def load(path: Path) -> PageIndex:
    return PageIndex(json.loads(path.read_text(encoding="utf-8")))
