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

from . import billing, config, llm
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


class JobCancelled(Exception):
    pass


def _run(job_id: str, req: GenerateRequest):
    job = JOBS[job_id]
    _execute(job, req)
    if job["cancelled"]:  # whatever the worker ended with, a cancelled job stays cancelled and has no result
        job.update(status="cancelled", result=None, error=None)


def _execute(job: dict, req: GenerateRequest):
    def progress(step: str):
        job["live_cost_usd"] = llm.get_usage()["cost_usd"]
        # Pause and cancel take effect between steps (an OpenAI request already sent can't be stopped mid-way).
        if job["cancelled"]:
            raise JobCancelled()
        if not job["resume_event"].is_set():
            job["waiting"] = True
            job["resume_event"].wait()
            job["waiting"] = False
            if job["cancelled"]:
                raise JobCancelled()
        job["steps"].append(step)

    try:
        job["result"] = generate(req.url, req.job_text, progress)
        job["status"] = "done"
    except JobCancelled:
        pass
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
        "model": f"{config.OPENAI_MODEL_STRONG}（作成） / {config.OPENAI_MODEL_FAST}（分析）",
        "gdrive_enabled": config.GDRIVE_ENABLED,
        "gdrive_token": config.GDRIVE_TOKEN.exists(),
    }


@app.post("/api/generate")
def start(req: GenerateRequest):
    if not (req.url or (req.job_text and req.job_text.strip())):
        raise HTTPException(400, "求人URLまたは求人本文を入力してください。")
    job_id = uuid.uuid4().hex[:12]
    ev = threading.Event()
    ev.set()
    JOBS[job_id] = {"status": "running", "steps": [], "result": None, "error": None, "need_text": False,
                    "paused": False, "waiting": False, "cancelled": False, "live_cost_usd": 0.0, "resume_event": ev}
    threading.Thread(target=_run, args=(job_id, req), daemon=True).start()
    return {"job_id": job_id}


def _job(job_id: str) -> dict:
    if job_id not in JOBS:
        raise HTTPException(404, "job not found")
    return JOBS[job_id]


def _public(job: dict) -> dict:
    return {k: v for k, v in job.items() if k != "resume_event"}


@app.get("/api/jobs/{job_id}")
def status(job_id: str):
    return _public(_job(job_id))


@app.post("/api/jobs/{job_id}/pause")
def pause(job_id: str):
    job = _job(job_id)
    if job["status"] == "running":
        job["paused"] = True
        job["resume_event"].clear()
    return _public(job)


@app.post("/api/jobs/{job_id}/resume")
def resume(job_id: str):
    job = _job(job_id)
    job["paused"] = False
    job["resume_event"].set()
    return _public(job)


@app.post("/api/jobs/{job_id}/cancel")
def cancel(job_id: str):
    job = _job(job_id)
    if job["status"] == "running":
        job.update(cancelled=True, paused=False, status="cancelled")
        job["resume_event"].set()  # wake a paused worker so it can stop
    return _public(job)


@app.get("/api/billing")
def billing_summary():
    return billing.summary()


@app.get("/api/jobs/{job_id}/pdf")
def download(job_id: str, inline: bool = False):
    job = JOBS.get(job_id)
    if not job or not job.get("result"):
        raise HTTPException(404, "PDF not ready")
    p = Path(job["result"]["pdf_path"])
    if not p.exists():
        raise HTTPException(404, "PDF file not found")
    return FileResponse(p, media_type="application/pdf", filename=p.name,
                        content_disposition_type="inline" if inline else "attachment")
