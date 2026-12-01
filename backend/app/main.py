"""FastAPI server. Jobs run in a background thread; the React UI polls /api/jobs/{id}."""
import threading
import traceback
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
import openai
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
    except openai.AuthenticationError:
        job.update(status="error", error="OPENAI_API_KEY が正しくありません。backend/.env を確認してください。")
    except openai.PermissionDeniedError:
        job.update(status="error", error="このAPIキーでは指定のモデルを利用できません。OpenAI の Project 設定（Limits → 利用可能なモデル）を確認してください。")
    except openai.NotFoundError:
        job.update(status="error", error="モデル名が見つかりません。backend/.env の OPENAI_MODEL_* を確認してください。")
    except openai.RateLimitError as e:
        if "insufficient_quota" in str(e):
            job.update(status="error", error="OpenAIのクレジット残高が不足しています。https://platform.openai.com/settings/organization/billing でチャージしてください。")
        else:
            job.update(status="error", error="OpenAI APIの利用上限に達しました。少し待ってから再実行してください。")
    except openai.BadRequestError as e:
        traceback.print_exc()
        msg = e.message or str(e)
        job.update(status="error", error=msg)
    except openai.APIStatusError as e:
        traceback.print_exc()
        job.update(status="error", error=f"OpenAI APIのエラー（{e.status_code}）。時間をおいて再実行してください。")
    except openai.APIConnectionError:
        job.update(status="error", error="OpenAI APIに接続できませんでした。ネットワークを確認して再実行してください。")
    except Exception as e:  # surface any other failure to the UI
        traceback.print_exc()
        job.update(status="error", error=f"{type(e).__name__}: {e}")


@app.get("/api/health")
def health():
    return {
        "api_key": bool(config.OPENAI_API_KEY),
        "model": f"{config.OPENAI_MODEL_STRONG}（カテゴリの基本） / {config.OPENAI_MODEL_FAST}（毎回）",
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
