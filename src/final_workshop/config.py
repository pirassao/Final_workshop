from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

UPLOAD_DIR = PROJECT_ROOT / "data"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)