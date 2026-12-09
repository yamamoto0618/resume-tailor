"""End-to-end job: URL/text -> analysis -> resume -> PDF -> Google Drive."""
import json
import re
import traceback
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import config, gdrive
from .fetcher import fetch_job_text
from .llm import get_usage, reset_usage, run_pipeline
from .pdf import build_context, render_pdf


PDF_FILE_NAME = "職 務 経 歴 書"


def _safe(s: str, n: int = 40) -> str:
    s = re.sub(r"[\\/:*?\"<>|\s【】\[\]（）()]+", "_", s).strip("_")
    return s[:n] or "job"


def generate(url: str | None, job_text: str | None, progress: Callable[[str], None] = lambda s: None) -> dict:
    candidate = json.loads(config.CANDIDATE_FILE.read_text(encoding="utf-8"))

    if job_text and job_text.strip():
        text = job_text.strip()
    elif url:
        progress("求人ページを取得中")
        text = fetch_job_text(url)
    else:
        raise ValueError("求人URLまたは求人本文が必要です。")

    reset_usage()
    analysis, resume, check = run_pipeline(candidate, text, progress)
    usage = get_usage()

    progress("PDFを作成中")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    name = candidate["name_initial"] if config.NAME_DISPLAY != "full" else candidate["name"].replace(" ", "")
    base = f"職務経歴書_{name}_{_safe(analysis.job_title)}_{stamp}"
    # the folder keeps the unique name; the file itself is always titled 職 務 経 歴 書 (shown as the Drive/browser tab title)
    pdf_path = config.OUTPUT_DIR / base / f"{PDF_FILE_NAME}.pdf"
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    (pdf_path.parent / "result.json").write_text(
        json.dumps(
            {"url": url, "job_text": text, "analysis": analysis.model_dump(), "resume": resume.model_dump(),
             "fact_check": check.model_dump(), "usage": usage},
            ensure_ascii=False, indent=1,
        ),
        encoding="utf-8",
    )

    render_pdf(build_context(candidate, analysis, resume, url), pdf_path)

    # The PDF already exists: a Drive failure must not lose it, so report it next to the download instead of failing.
    drive, drive_error = None, None
    if config.GDRIVE_ENABLED:
        progress("Google Driveへアップロード中")
        try:
            drive = gdrive.upload_pdf_in_new_folder(pdf_path, base)
        except Exception as e:
            traceback.print_exc()
            drive_error = f"{type(e).__name__}: {e}"
            if "invalid_scope" in str(e) or "invalid_grant" in str(e):
                drive_error += ("（Google Driveの認証をやり直してください：backend/credentials/token.json を削除し、"
                                "cd backend && .venv/bin/python -m app.gdrive auth を実行）")

    return {
        "pdf_path": str(pdf_path),
        "pdf_name": pdf_path.name,
        "usage": {k: v for k, v in usage.items() if k != "per_call"},
        "drive": drive,
        "drive_error": drive_error,
        "analysis": analysis.model_dump(),
        "requirement_checks": [c.model_dump() for c in resume.requirement_checks],
        "fact_issues_fixed": [i.model_dump() for i in check.issues],
    }
