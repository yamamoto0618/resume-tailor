"""FastAPI server. Jobs run in a background thread; the React UI polls /api/jobs/{id}."""
import threading
import traceback
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import config
from .fetcher import FetchError
from .service import generate

app = FastAPI(title="業務委託 職務経歴書ジェネレーター")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

JOBS: dict[str, dict] = {}


class GenerateRequest(BaseModel):
    url: str | None = None
    job_text: str | None = None


def _run(job_id: str, req: GenerateRequest):
    job = JOBS[job_id]

    def progress(step: str):
        job["steps"].append(step)

    try:
        job["result"] = generate(req.url, req.job_text, progress)
        job["status"] = "done"
    except FetchError as e:
        job.update(status="error", error=str(e), need_text=True)
    except Exception as e:  # surface any failure to the UI
        traceback.print_exc()
        msg = str(e)
        if "credits" in msg or "insufficient_quota" in msg:
            msg = "OpenAIのクレジットが残っていません。https://platform.openai.com/settings/organization/billing/ でチャージしてください。"
        elif "APIConnectionError" in type(e).__name__:
            msg = "OpenAI APIに接続できませんでした。ネットワークを確認して再実行してください。"
        else:
            msg = f"{type(e).__name__}: {msg}"
        job.update(status="error", error=msg)


@app.get("/api/health")
def health():
    return {
        "openai_key": bool(config.OPENAI_API_KEY),
        "model": config.OPENAI_MODEL,
        "gdrive_enabled": config.GDRIVE_ENABLED,
        "gdrive_token": config.GDRIVE_TOKEN.exists(),
    }


@app.post("/api/generate")
def start(req: GenerateRequest):
    if not (req.url or (req.job_text and req.job_text.strip())):
        raise HTTPException(400, "求人URLまたは求人本文を入力してください。")
    job_id = uuid.uuid4().hex[:12]
    JOBS[job_id] = {"status": "running", "steps": [], "result": None, "error": None, "need_text": False}
    threading.Thread(target=_run, args=(job_id, req), daemon=True).start()
    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}")
def status(job_id: str):
    if job_id not in JOBS:
        raise HTTPException(404, "job not found")
    return JOBS[job_id]


@app.get("/api/jobs/{job_id}/pdf")
def download(job_id: str):
    job = JOBS.get(job_id)
    if not job or not job.get("result"):
        raise HTTPException(404, "PDF not ready")
    p = Path(job["result"]["pdf_path"])
    return FileResponse(p, media_type="application/pdf", filename=p.name)
