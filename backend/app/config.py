import os
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = BACKEND_DIR.parent
load_dotenv(BACKEND_DIR / ".env")

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-5")
# Only sent to reasoning models (gpt-5*, o*). Empty string disables.
OPENAI_REASONING_EFFORT = os.getenv("OPENAI_REASONING_EFFORT", "medium")

CANDIDATE_FILE = Path(os.getenv("CANDIDATE_FILE", BACKEND_DIR / "app/data/candidate_kubota.json"))
NAME_DISPLAY = os.getenv("NAME_DISPLAY", "full")

OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", PROJECT_DIR / "output"))

GDRIVE_ENABLED = os.getenv("GDRIVE_ENABLED", "true").lower() == "true"
GDRIVE_CLIENT_SECRET = Path(os.getenv("GDRIVE_CLIENT_SECRET", BACKEND_DIR / "credentials/client_secret.json"))
GDRIVE_TOKEN = Path(os.getenv("GDRIVE_TOKEN", BACKEND_DIR / "credentials/token.json"))
# Optional: put every per-job folder under this Drive folder.
GDRIVE_PARENT_FOLDER_ID = os.getenv("GDRIVE_PARENT_FOLDER_ID", "") or None

# "ideal": keep Kubota's career skeleton, re-target project content/stack/industry to each job (comparison sample)
# "factual": only re-word Kubota's real projects
RESUME_MODE = os.getenv("RESUME_MODE", "ideal")
