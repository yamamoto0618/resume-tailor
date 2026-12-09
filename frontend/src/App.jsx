import { useEffect, useRef, useState } from "react";

export default function App() {
  const [url, setUrl] = useState("");
  const [jobText, setJobText] = useState("");
  const [showPaste, setShowPaste] = useState(false);
  const [job, setJob] = useState(null);
  const [jobId, setJobId] = useState(null);
  const [health, setHealth] = useState(null);
  const [error, setError] = useState("");
  const [billing, setBilling] = useState(null);
  const timer = useRef(null);

  const loadBilling = () =>
    fetch("/api/billing").then((r) => r.json()).then(setBilling).catch(() => setBilling(null));

  useEffect(() => {
    fetch("/api/health").then((r) => r.json()).then(setHealth).catch(() => setHealth(null));
    loadBilling();
    const t = setInterval(loadBilling, 30000);
    return () => clearInterval(t);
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
        loadBilling();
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

  async function togglePause() {
    const r = await fetch(`/api/jobs/${jobId}/${job.paused ? "resume" : "pause"}`, { method: "POST" });
    if (r.ok) setJob(await r.json());
  }

  async function cancelJob() {
    if (!window.confirm("作成を中止しますか？（PDFは作成されません）")) return;
    const r = await fetch(`/api/jobs/${jobId}/cancel`, { method: "POST" });
    if (r.ok) {
      clearInterval(timer.current);
      setJob(await r.json());
      loadBilling();
    }
  }

  const running = job?.status === "running";
  const res = job?.result;
  // the running job's spend is not in result.json yet: add it so the balance moves while generating
  const live = running ? job?.live_cost_usd || 0 : 0;
  const usd = (v) => (v == null ? "－" : `$${v.toFixed(2)}`);
  const appSide = billing?.spend_source === "app";
  const spent = billing ? (appSide ? billing.app_spend_usd + live : billing.org_spend_usd) : null;

  return (
    <div className="wrap">
      {health && (!health.api_key || (health.gdrive_enabled && !health.gdrive_token)) && (
        <div className="warn">
          {!health.api_key && <div>OPENAI_API_KEY が未設定です（backend/.env）。</div>}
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
            {job.steps.map((s, i, arr) => (
              <li key={s} className={running && i === arr.length - 1 ? "active" : "done"}>{s}</li>
            ))}
          </ol>
          {running && (
            <div className="row">
              <button type="button" className={job.paused ? "" : "secondary"} onClick={togglePause}>
                {job.paused ? "▶ 再開" : "⏸ 一時停止"}
              </button>
              <button type="button" className="danger" onClick={cancelJob}>■ 中止</button>
              {job.paused && (
                <span className="muted">
                  {job.waiting
                    ? "一時停止中です。「再開」で続きから作成します。"
                    : "実行中のAI呼び出しが終わった時点で一時停止します…"}
                </span>
              )}
            </div>
          )}
          {job.status === "cancelled" && (
            <div className="muted">作成を中止しました。PDFは作成されていません。</div>
          )}
          {job.status === "error" && <div className="err">{job.error}</div>}
          {res && (
            <div className="result">
              <div className="row">
                <a className="button" href={`/api/jobs/${jobId}/pdf`} download>⬇ PDFをダウンロード</a>
                <a href={`/api/jobs/${jobId}/pdf?inline=1`} target="_blank" rel="noreferrer">ブラウザで開く</a>
              </div>
              <div className="muted">保存先：{res.pdf_path}</div>
              {res.drive && (
                <>
                  <div className="label">Google Drive（閲覧者：リンクを知っている全員）</div>
                  <a className="big" href={res.drive.file_url} target="_blank" rel="noreferrer">{res.drive.file_url}</a>
                  <div className="row">
                    <button onClick={() => navigator.clipboard.writeText(res.drive.file_url)}>リンクをコピー</button>
                    <a href={res.drive.folder_url} target="_blank" rel="noreferrer">フォルダを開く</a>
                  </div>
                </>
              )}
              {res.drive_error && (
                <div className="err">Google Driveへのアップロードに失敗しました（PDFは上のボタンからダウンロードできます）。{"\n"}{res.drive_error}</div>
              )}

              {res.usage && (
                <p className="muted">
                  AI呼び出し {res.usage.calls} 回{" ／ "}費用 約${res.usage.cost_usd?.toFixed(3)}（tokens: in {res.usage.input_tokens?.toLocaleString()}・cache {res.usage.cache_read_tokens?.toLocaleString()}・out {res.usage.output_tokens?.toLocaleString()}）
                </p>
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
                <p className="muted">自動チェックで未解消の指摘が {res.fact_issues_fixed.length} 件あります。</p>
              )}
            </div>
          )}
        </div>
      )}

      {billing && (
        <footer className="billing">
          <span>
            OpenAI 残高:{" "}
            <b>
              {billing.balance_usd == null
                ? "未設定（backend/.env の OPENAI_CREDIT_USD）"
                : usd(billing.balance_usd - (appSide ? live : 0))}
            </b>
          </span>
          <span>
            {billing.since} からの利用額: {usd(spent)}
            {appSide ? "（このアプリ分）" : "（組織全体・Costs API）"}
          </span>
          {running && live > 0 && <span>作成中のジョブ: ${live.toFixed(3)}</span>}
          {billing.error && <span className="err">{billing.error}</span>}
        </footer>
      )}
    </div>
  );
}
