import os
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = BACKEND_DIR.parent
load_dotenv(BACKEND_DIR / ".env")

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
# Strong model: writes the resume for each post. Fast model: analyzes the post.
OPENAI_MODEL_STRONG = os.getenv("OPENAI_MODEL_STRONG", "gpt-6.2-sol")
OPENAI_MODEL_FAST = os.getenv("OPENAI_MODEL_FAST", "gpt-6-luna")
# Reasoning effort: low | medium | high (empty disables)
OPENAI_EFFORT_STRONG = os.getenv("OPENAI_EFFORT_STRONG", "high")
OPENAI_EFFORT_FAST = os.getenv("OPENAI_EFFORT_FAST", "medium")

# Footer balance. OpenAI exposes no balance API for normal keys: balance = OPENAI_CREDIT_USD - spend since OPENAI_CREDIT_SINCE.
OPENAI_CREDIT_USD = float(os.getenv("OPENAI_CREDIT_USD")) if os.getenv("OPENAI_CREDIT_USD") else None
OPENAI_CREDIT_SINCE = os.getenv("OPENAI_CREDIT_SINCE", "")  # e.g. 2026-12-01 (empty = start of this month)
# Optional admin key (platform.openai.com > Admin keys): org-wide spend from the Costs API instead of this app's own.
OPENAI_ADMIN_KEY = os.getenv("OPENAI_ADMIN_KEY", "")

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
