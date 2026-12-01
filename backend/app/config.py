import os
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = BACKEND_DIR.parent
load_dotenv(BACKEND_DIR / ".env")

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
# Strong model: writes each category's base resume once. Fast model: analyzes, tailors and reviews every post.
OPENAI_MODEL_STRONG = os.getenv("OPENAI_MODEL_STRONG", "gpt-6.2-sol")
OPENAI_MODEL_FAST = os.getenv("OPENAI_MODEL_FAST", "gpt-6-luna")
# Reasoning effort: low | medium | high (empty disables)
OPENAI_EFFORT_STRONG = os.getenv("OPENAI_EFFORT_STRONG", "high")
OPENAI_EFFORT_FAST = os.getenv("OPENAI_EFFORT_FAST", "medium")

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

# Category bases: one high-quality base resume per job category (job type x main stack).
# Every post is tailored from its category base with the fast model.
CATEGORY_DIR = Path(os.getenv("CATEGORY_DIR", BACKEND_DIR / "categories"))
# If a matched base proves less than this share of the post's technical 必須, treat the post as a new category.
CATEGORY_MIN_MUST_COVERAGE = float(os.getenv("CATEGORY_MIN_MUST_COVERAGE", "0.5"))
