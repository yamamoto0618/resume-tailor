# 業務委託 職務経歴書ジェネレーター

求人URL（または本文）を入力すると、窪田さんの実際の経歴だけを使って、その求人に合わせたサンプル職務経歴書を作成し、PDFにします。
PDFは Google Drive の新しいフォルダ（1フォルダ1PDF）にアップロードされ、「リンクを知っている全員：閲覧者」で共有されます。結果として共有リンクが返ります。

```
求人URL ──► 取得（Green など公開ページ）／本文貼り付け（BizReach・doda・Wantedly）
        ──► ① 求人分析（必須・尚可・選考ポイント・背景・人材像・案件タイプ）
        ──► ② 職務経歴書の作成（作成ルール＋168件の案件分析をもとに）
        ──► ③ 事実確認（経歴にない記述を検出したら、1回作り直す）
        ──► PDF（A4）──► Google Drive：フォルダ作成 → アップロード → リンク共有
```

## 作成モード（`.env` の `RESUME_MODE`）
| モード | 内容 |
|---|---|
| `ideal`（既定） | **比較用の理想サンプル。** 窪田さんの経歴の骨格（所属企業、案件数、期間、体制人数、キャリアの成長段階、仕事の進め方）は保ちます。案件名・業界・技術・担当業務は求人の必須・尚可に合わせて組み直します（例：モバイル求人なら Flutter / Swift / Kotlin の案件に）。スキル年数は案件期間の合計から自動で計算するので、スキル表と職務経歴は必ず一致します。作成後に別のレビューで「骨格の維持・必須の充足・時代考証・整合性・AIっぽさ」を確認し、指摘があれば1回作り直します。 |
| `factual` | 窪田さんの実際の案件だけを使い、言い回しと強調だけを求人に合わせます（事実確認つき）。 |

`ideal` モードのPDFには、フッターに「比較用サンプル（実在の経歴ではありません）」と小さく入ります（`SAMPLE_FOOTER` で変更できます。空にすると表示しません）。
実名入りで、本人にない経験を含む書類なので、本人の経歴書として提出したり、クライアントに渡したりしないでください。

## PDFの構成
1. **職務要約**（3〜5文）と経歴の年表
2. **活かせる経験・知識・技術**：強みを3〜5行の箇条書きで（求人の要件文は写さず、自然な文で書く）
3. **実務経験**：スキル年数表（種類ごとに2列で並べる）
4. **自己PR**
5. **職務経歴**
   - 直近順、項番つき、業界つき
   - 案件ごとに 概要／役割／担当フェーズ／担当業務／主な取り組み・工夫した点（先頭は本人の判断が分かる一文）／成果／開発環境／規模
6. 資格

本文には「項番N」の参照を出しません（プロンプトで禁止し、残った場合もコードで除去）。
スキル〇×回答と求人分析はPDFには入れず、画面と `result.json` に出します。

期間・体制・役割・工程・技術は、毎回 [candidate_kubota.json](backend/app/data/candidate_kubota.json) からそのまま入ります（LLMは変更できません）。
LLMが書くのは、どの案件をどこまで詳しく書くか、言い回し、要約・PR・対応表だけです。

## セットアップ

### 1. バックエンド
```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
# backend/.env を編集する：OPENAI_API_KEY=sk-...（OPENAI_MODEL も必要に応じて）
```

### 2. Google Drive（初回のみ）
1. https://console.cloud.google.com/ でプロジェクトを作成し、**Google Drive API** を有効にする。
2. 「APIとサービス → OAuth同意画面」を設定する（外部・テストユーザーに自分のアカウントを追加）。
3. 「認証情報 → 認証情報を作成 → OAuth クライアント ID → **デスクトップ アプリ**」を作成し、JSONをダウンロードする。
4. ダウンロードしたJSONを `backend/credentials/client_secret.json` に保存する。
5. 次を実行し、ブラウザでログインして許可する（`credentials/token.json` が作成される）。
   ```bash
   cd backend && .venv/bin/python -m app.gdrive auth
   ```
   スコープは `drive.file` です（このアプリが作ったファイルとフォルダにだけアクセスします）。
   特定のフォルダの下に作りたい場合は、`.env` の `GDRIVE_PARENT_FOLDER_ID` にそのフォルダのIDを入れてください（このアプリで作ったフォルダか、共有ドライブを推奨）。

### 3. フロントエンド
```bash
cd frontend && npm install
```

## 起動
```bash
# ターミナル1
cd backend && .venv/bin/uvicorn app.main:app --port 8000
# ターミナル2
cd frontend && npx vite
# → http://localhost:5173
```

CLIだけで使う場合：
```bash
cd backend
.venv/bin/python -m app.cli "https://www.green-japan.com/company/xxxx/job/yyyy"
.venv/bin/python -m app.cli --text-file job.txt     # 本文を貼り付けたテキストファイル
```

出力先：`output/<職務経歴書_..._日時>/` に PDF と `result.json`（求人本文・分析・生成内容・事実確認の結果）が保存されます。

## 求人サイトの取得可否（2026/11 時点で確認）
| サイト | URL取得 | 備考 |
|---|---|---|
| Green | ○ | 本文をそのまま取得 |
| Wantedly | × | ブラウザ以外からのアクセスを 403 で拒否（ヘッドレスブラウザでも不可）。本文を貼り付け |
| BizReach / doda | × | ログインが必要またはアクセス拒否。本文を貼り付け |
| 企業採用ページ・エージェント案件ページ | ○の場合が多い | |

取得に失敗すると、画面に本文の貼り付け欄が自動で開きます。

## 調整するファイル
- [backend/app/knowledge/writing_rules.md](backend/app/knowledge/writing_rules.md)：職務経歴書の作成ルール（読み手別の観点、案件欄の書き方、業務委託での強調点）
- [backend/app/knowledge/market_insights.md](backend/app/knowledge/market_insights.md)：168件の案件分析から抽出した選考の実態
- [docs/案件分析レポート.md](docs/案件分析レポート.md)：必須・尚可・選考ポイント・背景と業界・人材像のレポート
- `knowledge/` 配下の `.md` はすべてプロンプトに読み込まれます。ファイルを追加するだけで知識を増やせます。
- 別の候補者で使う場合は、同じ形式の JSON を作り、`.env` の `CANDIDATE_FILE` で指定します。
