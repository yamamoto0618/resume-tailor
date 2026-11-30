"""Google Drive: one new folder per PDF, upload, share the PDF as 'anyone with the link: viewer'.

Uses OAuth (your own Google account) because service accounts have no My Drive storage quota.
Run once:  python -m app.gdrive auth   -> opens a browser and saves credentials/token.json
"""
import sys
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

from . import config

# drive.file = only files/folders this app creates. Enough for create + share.
SCOPES = ["https://www.googleapis.com/auth/drive.file"]


def _creds() -> Credentials:
    creds = None
    if config.GDRIVE_TOKEN.exists():
        creds = Credentials.from_authorized_user_file(str(config.GDRIVE_TOKEN), SCOPES)
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        config.GDRIVE_TOKEN.write_text(creds.to_json())
        return creds
    raise RuntimeError("Google Drive 未認証です。`cd backend && .venv/bin/python -m app.gdrive auth` を実行してください。")


def authorize() -> None:
    if not config.GDRIVE_CLIENT_SECRET.exists():
        sys.exit(f"OAuth client secret が見つかりません: {config.GDRIVE_CLIENT_SECRET}")
    flow = InstalledAppFlow.from_client_secrets_file(str(config.GDRIVE_CLIENT_SECRET), SCOPES)
    creds = flow.run_local_server(port=0)
    config.GDRIVE_TOKEN.parent.mkdir(parents=True, exist_ok=True)
    config.GDRIVE_TOKEN.write_text(creds.to_json())
    print(f"保存しました: {config.GDRIVE_TOKEN}")


def upload_pdf_in_new_folder(pdf_path: Path, folder_name: str) -> dict:
    svc = build("drive", "v3", credentials=_creds(), cache_discovery=False)

    folder_meta = {"name": folder_name, "mimeType": "application/vnd.google-apps.folder"}
    if config.GDRIVE_PARENT_FOLDER_ID:
        folder_meta["parents"] = [config.GDRIVE_PARENT_FOLDER_ID]
    folder = svc.files().create(body=folder_meta, fields="id, webViewLink", supportsAllDrives=True).execute()

    media = MediaFileUpload(str(pdf_path), mimetype="application/pdf", resumable=True)
    f = svc.files().create(
        body={"name": pdf_path.name, "parents": [folder["id"]]},
        media_body=media,
        fields="id, webViewLink",
        supportsAllDrives=True,
    ).execute()

    svc.permissions().create(
        fileId=f["id"], body={"type": "anyone", "role": "reader"}, supportsAllDrives=True
    ).execute()

    return {
        "file_id": f["id"],
        "file_url": f["webViewLink"],
        "folder_id": folder["id"],
        "folder_url": folder["webViewLink"],
    }


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "auth":
        authorize()
    else:
        print("usage: python -m app.gdrive auth")
