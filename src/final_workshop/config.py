import os
from pathlib import Path

from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parents[2]

load_dotenv(PROJECT_ROOT / ".env")


UPLOAD_DIR = PROJECT_ROOT / "data"
RAG_STORAGE = Path(os.getenv("RAG_STORAGE", str(PROJECT_ROOT / "work/uploads")))
RAG_CONFIG = Path(os.getenv("RAG_CONFIG", str(PROJECT_ROOT / ".env")))

CASE_SERVICE_URL = os.getenv("CASE_SERVICE_URL")
CASE_SERVICE_TOKEN = os.getenv("CASE_SERVICE_TOKEN")


# Assistant API
ASSISTANT_API_URL = os.getenv(
    "ASSISTANT_API_URL",
    "http://127.0.0.1:8000",
)


# LLM configuration
LLM_BASE_URL = os.getenv(
    "LLM_BASE_URL",
    "https://openrouter.ai/api/v1",
)

LLM_MODEL = os.getenv(
    "LLM_MODEL",
    "qwen/qwen3.6-35b-a3b",
)

LLM_API_KEY = (
    os.getenv("LLM_API_KEY")
    or os.getenv("OPENROUTER_API_KEY")
)
