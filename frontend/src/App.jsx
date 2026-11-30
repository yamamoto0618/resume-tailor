import { useEffect, useRef, useState } from "react";

const PIPELINE = [
  "求人ページを取得中",
  "求人票を分析中",
  "職務経歴書を作成中",
  "事実確認中",
  "PDFを作成中",
  "Google Driveへアップロード中",
];

export default function App() {
  const [url, setUrl] = useState("");
  const [jobText, setJobText] = useState("");
  const [showPaste, setShowPaste] = useState(false);
  const [job, setJob] = useState(null);
  const [jobId, setJobId] = useState(null);
  const [health, setHealth] = useState(null);
  const [error, setError] = useState("");
  const timer = useRef(null);

  useEffect(() => {
    fetch("/api/health").then((r) => r.json()).then(setHealth).catch(() => setHealth(null));
  }, []);

  useEffect(() => {
    if (!jobId) return;
    timer.current = setInterval(async () => {
      const r = await fetch(`/api/jobs/${jobId}`);
      const j = await r.json();
      setJob(j);
      if (j.status !== "running") {
        clearInterval(timer.current);
        if (j.need_text) setShowPaste(true);
      }
    }, 1500);
    return () => clearInterval(timer.current);
  }, [jobId]);

  async function submit(e) {
    e.preventDefault();
    setError("");
    setJob(null);
    const r = await fetch("/api/generate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: url.trim() || null, job_text: jobText.trim() || null }),
    });
    const j = await r.json();
    if (!r.ok) return setError(j.detail || "エラーが発生しました");
    setJob({ status: "running", steps: [] });
    setJobId(j.job_id);
  }

  const running = job?.status === "running";
  const res = job?.result;

  return (
    <div className="wrap">
      <header>
        <h1>業務委託 職務経歴書ジェネレーター</h1>
        <p className="sub">求人URLから、窪田さんの経歴をもとに求人ごとのサンプル職務経歴書（PDF）を作成し、Google Driveで共有します。</p>
      </header>

      {health && (!health.openai_key || (health.gdrive_enabled && !health.gdrive_token)) && (
        <div className="warn">
          {!health.openai_key && <div>OPENAI_API_KEY が未設定です（backend/.env）。</div>}
          {health.gdrive_enabled && !health.gdrive_token && (
            <div>Google Drive 未認証です：<code>cd backend && .venv/bin/python -m app.gdrive auth</code></div>
          )}
        </div>
      )}

      <form onSubmit={submit} className="card">
        <label>求人URL（Wantedly / Green / BizReach / doda など）</label>
        <input
          type="url"
          placeholder="https://www.wantedly.com/projects/..."
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          disabled={running}
        />
        <button type="button" className="link" onClick={() => setShowPaste(!showPaste)}>
          {showPaste ? "▲ 本文の貼り付けを閉じる" : "▼ ログインが必要なページは本文を貼り付け"}
        </button>
        {showPaste && (
          <textarea
            rows={10}
            placeholder="求人ページの本文をそのまま貼り付けてください（貼り付けた場合はURLより優先）"
            value={jobText}
            onChange={(e) => setJobText(e.target.value)}
            disabled={running}
          />
        )}
        <button type="submit" disabled={running || (!url.trim() && !jobText.trim())}>
          {running ? "作成中…" : "職務経歴書を作成"}
        </button>
        {health && <div className="meta">model: {health.model}</div>}
      </form>

      {error && <div className="err">{error}</div>}

      {job && (
        <div className="card">
          <ol className="steps">
            {PIPELINE.filter((s) => job.steps.includes(s) || (running && s === job.steps.at(-1))).map((s, i, arr) => (
              <li key={s} className={running && i === arr.length - 1 ? "active" : "done"}>{s}</li>
            ))}
            {job.steps.includes("事実確認中") && job.steps.includes("事実誤りを修正中") && (
              <li className="done">事実誤りを修正</li>
            )}
          </ol>
          {job.status === "error" && <div className="err">{job.error}</div>}
          {res && (
            <div className="result">
              {res.drive ? (
                <>
                  <div className="label">Google Drive（閲覧者：リンクを知っている全員）</div>
                  <a className="big" href={res.drive.file_url} target="_blank" rel="noreferrer">{res.drive.file_url}</a>
                  <div className="row">
                    <button onClick={() => navigator.clipboard.writeText(res.drive.file_url)}>リンクをコピー</button>
                    <a href={res.drive.folder_url} target="_blank" rel="noreferrer">フォルダを開く</a>
                    <a href={`/api/jobs/${jobId}/pdf`}>PDFをダウンロード</a>
                  </div>
                </>
              ) : (
                <a className="big" href={`/api/jobs/${jobId}/pdf`}>PDFをダウンロード</a>
              )}

              <h3>{res.analysis.job_title}</h3>
              <p className="muted">{res.analysis.archetype} ／ {res.analysis.industry} ／ {res.analysis.employment_type}</p>
              <p>{res.analysis.lead_strategy}</p>

              <h4>スキル〇×</h4>
              <table>
                <tbody>
                  {res.requirement_checks.map((c, i) => (
                    <tr key={i}>
                      <td className={`lv lv-${c.level}`}>{c.level}</td>
                      <td>{c.must ? "必須" : "尚可"}</td>
                      <td>{c.requirement}<div className="muted">{c.answer}</div></td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {res.fact_issues_fixed.length > 0 && (
                <p className="muted">事実確認で {res.fact_issues_fixed.length} 件の表現を修正しました。</p>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
