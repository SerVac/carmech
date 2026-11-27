import pytest

from app.config import MANUALS_DIR
from app.kb import build

PDFS = sorted(MANUALS_DIR.glob("*.pdf")) if MANUALS_DIR.exists() else []


@pytest.mark.skipif(not PDFS, reason="руководства не выложены в docs/manuals")
def test_build_extracts_pages(tmp_path):
    manual = PDFS[0]
    out = tmp_path / "pages.json"
    count = build.build({manual.stem: manual}, out)
    assert count > 0
    assert build.load(out).pages[0]["page"] == 1
