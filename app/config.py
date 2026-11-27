import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

ML_URL = os.environ.get("MOCK_ML_URL", "http://127.0.0.1:8001")
TOIR_URL = os.environ.get("MOCK_TOIR_URL", "http://127.0.0.1:8002")

LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "").rstrip("/")
LLM_API_KEY = os.environ.get("LLM_API_KEY", "")
LLM_MODEL = os.environ.get("LLM_MODEL", "")

# Рантайм агента. opencode — основной (specs/2026-11-26-architecture-decision.md),
# direct — запасной цикл в этом же процессе, если спайк OpenCode не пройден.
RUNTIME = os.environ.get("RUNTIME", "direct")
OPENCODE_URL = os.environ.get("OPENCODE_URL", "http://opencode:4096").rstrip("/")
OPENCODE_TOKEN = os.environ.get("OPENCODE_TOKEN", "")
MCP_TOKEN = os.environ.get("MCP_TOKEN", "")

DB_PATH = Path(os.environ.get("CARMECH_DB", ROOT / "carmech.db"))
PAGES_PATH = Path(os.environ.get("CARMECH_PAGES", ROOT / "pages.json"))
MANUALS_DIR = Path(os.environ.get("MANUALS_DIR", ROOT / "docs" / "manuals"))

SCORE_HIGH = 0.75
SCORE_MEDIUM = 0.6
