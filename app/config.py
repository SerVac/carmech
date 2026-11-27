import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

ML_URL = os.environ.get("MOCK_ML_URL", "http://127.0.0.1:8001")
TOIR_URL = os.environ.get("MOCK_TOIR_URL", "http://127.0.0.1:8002")

LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "").rstrip("/")
LLM_API_KEY = os.environ.get("LLM_API_KEY", "")
LLM_MODEL = os.environ.get("LLM_MODEL", "")

# Рантайм агента. Спайк OpenCode V2 пройден (specs/2026-11-27-spike-result-and-state.md),
# но по умолчанию direct: он не требует второго контейнера и проверен приёмкой.
RUNTIME = os.environ.get("RUNTIME", "direct")
OPENCODE_URL = os.environ.get("OPENCODE_URL", "http://opencode:4096").rstrip("/")
OPENCODE_PASSWORD = os.environ.get("OPENCODE_PASSWORD", "")
OPENCODE_AGENT = os.environ.get("OPENCODE_AGENT", "mechanic")
OPENCODE_DIRECTORY = os.environ.get("OPENCODE_DIRECTORY", "/workspace")
OPENCODE_TIMEOUT = float(os.environ.get("OPENCODE_TIMEOUT", "120"))
MCP_TOKEN = os.environ.get("MCP_TOKEN", "")

DB_PATH = Path(os.environ.get("CARMECH_DB", ROOT / "carmech.db"))
PAGES_PATH = Path(os.environ.get("CARMECH_PAGES", ROOT / "pages.json"))
MANUALS_DIR = Path(os.environ.get("MANUALS_DIR", ROOT / "docs" / "manuals"))

SCORE_HIGH = 0.75
SCORE_MEDIUM = 0.6
