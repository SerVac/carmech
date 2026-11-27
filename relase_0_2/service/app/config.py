import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

ML_URL = os.environ.get("MOCK_ML_URL", "http://127.0.0.1:8001")
TOIR_URL = os.environ.get("MOCK_TOIR_URL", "http://127.0.0.1:8002")

KB_API_URL = os.environ.get("KB_API_URL", "http://app:8000").rstrip("/")
KB_API_TIMEOUT = float(os.environ.get("KB_API_TIMEOUT", "10"))

OPENCODE_URL = os.environ.get("OPENCODE_URL", "http://opencode:4096").rstrip("/")
OPENCODE_PASSWORD = os.environ.get("OPENCODE_PASSWORD", "")
OPENCODE_AGENT = os.environ.get("OPENCODE_AGENT", "mechanic")
OPENCODE_DIRECTORY = os.environ.get("OPENCODE_DIRECTORY", "/workspace")
OPENCODE_TIMEOUT = float(os.environ.get("OPENCODE_TIMEOUT", "120"))
MCP_TOKEN = os.environ.get("MCP_TOKEN", "")

DB_PATH = Path(os.environ.get("CARMECH_DB", ROOT / "carmech.db"))
SCORE_HIGH = 0.75
SCORE_MEDIUM = 0.6
