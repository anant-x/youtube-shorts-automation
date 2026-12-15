# One-time setup (YouTube Data API v3 + OAuth):
# 1. Google Cloud Console → enable "YouTube Data API v3".
# 2. Credentials → OAuth client ID → Desktop app → download as credentials.json here.
# 3. Run:  python uploader.py --authenticate
#    Opens browser; saves token.pickle after consent.
# 4. GitHub Actions secret GOOGLE_TOKEN = base64 of token.pickle:
#      macOS/Linux:  base64 -i token.pickle | pbcopy   (or pipe to gh secret set)
# 5. Daily automation: GitHub Actions runs python main.py --create-only then python uploader.py.
#    Or upload an existing short manually: python uploader.py

import argparse
import base64
import os
import pickle
import shutil
import sys
from pathlib import Path

WORK_DIR = Path(__file__).resolve().parent
SHORT_PATH = WORK_DIR / "short.mp4"
LEGACY_SHORT_PATH = WORK_DIR / "shorts.mp4"
TITLE_PATH = WORK_DIR / "title.txt"
CREDENTIALS_PATH = WORK_DIR / "credentials.json"
TOKEN_PICKLE_PATH = WORK_DIR / "token.pickle"
TOKEN_JSON_PATH = WORK_DIR / "token.json"
VOICE_PATH = WORK_DIR / "voice.mp3"
CLIPS_DIR = WORK_DIR / "clips"

DESCRIPTION = "Follow for daily facts!\n#shorts #facts #viral"
YOUTUBE_SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]


def log(step: str, message: str) -> None:
    print(f"[{step}] {message}", flush=True)


def decode_google_token_secret() -> None:
    """Write token.pickle from GOOGLE_TOKEN (base64) when running in CI."""
    if TOKEN_PICKLE_PATH.exists():
        return
    raw = os.environ.get("GOOGLE_TOKEN")
    if not raw:
        return
    try:
        TOKEN_PICKLE_PATH.write_bytes(base64.b64decode(raw.strip()))
        log("auth", "Decoded GOOGLE_TOKEN secret → token.pickle")
    except Exception as exc:
        raise RuntimeError(f"Failed to decode GOOGLE_TOKEN: {exc}") from exc


def _load_creds_from_json():
    import json

    from google.oauth2.credentials import Credentials

    if not TOKEN_JSON_PATH.exists():
        return None
    if not CREDENTIALS_PATH.exists():
        raise RuntimeError(
            f"{CREDENTIALS_PATH.name} required with token.json (needs client_id / client_secret)."
        )
    try:
        with open(TOKEN_JSON_PATH, encoding="utf-8") as token_file:
            token_info = json.load(token_file)
        with open(CREDENTIALS_PATH, encoding="utf-8") as cred_file:
            cred_data = json.load(cred_file)
        client = cred_data.get("installed") or cred_data.get("web")
        if not client:
            raise RuntimeError("credentials.json must contain an 'installed' OAuth client.")
        token_info.setdefault("client_id", client["client_id"])
        token_info.setdefault("client_secret", client["client_secret"])
        token_info.setdefault("token_uri", client.get("token_uri", "https://oauth2.googleapis.com/token"))
        creds = Credentials.from_authorized_user_info(token_info, YOUTUBE_SCOPES)
        log("auth", f"Loaded OAuth token from {TOKEN_JSON_PATH.name}")
        return creds
    except Exception as exc:
        raise RuntimeError(f"Failed to load token.json: {exc}") from exc


def load_credentials_from_pickle():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    decode_google_token_secret()

    creds = None
    if TOKEN_PICKLE_PATH.exists():
        try:
            with open(TOKEN_PICKLE_PATH, "rb") as token_file:
                creds = pickle.load(token_file)
        except Exception as exc:
            raise RuntimeError(f"Failed to load token.pickle: {exc}") from exc
        if not isinstance(creds, Credentials):
            raise RuntimeError("token.pickle does not contain valid Credentials.")
    else:
        creds = _load_creds_from_json()

    if creds is None:
        raise RuntimeError(
            f"{TOKEN_PICKLE_PATH.name} not found. Run: python uploader.py --authenticate "
            "or set GOOGLE_TOKEN secret (base64 of token.pickle)."
        )

    if creds.valid:
        log("auth", "OAuth token is valid.")
        return creds

    if creds.expired and creds.refresh_token:
        try:
            log("auth", "Refreshing expired OAuth token...")
            creds.refresh(Request())
            with open(TOKEN_PICKLE_PATH, "wb") as token_file:
                pickle.dump(creds, token_file)
            log("auth", "Token refreshed and saved to token.pickle.")
            try:
                TOKEN_JSON_PATH.write_text(creds.to_json(), encoding="utf-8")
            except Exception:
                pass
            return creds
        except Exception as exc:
            raise RuntimeError(f"Token refresh failed: {exc}") from exc

    raise RuntimeError(
        "OAuth token expired and cannot refresh. Re-run: python uploader.py --authenticate"
    )


def run_local_oauth():
    from google_auth_oauthlib.flow import InstalledAppFlow

    if not CREDENTIALS_PATH.exists():
        raise RuntimeError(
            f"{CREDENTIALS_PATH.name} not found. Download Desktop OAuth JSON from Google Cloud."
        )

    log("auth", "Starting Desktop OAuth flow (browser)...")
    try:
        flow = InstalledAppFlow.from_client_secrets_file(
            str(CREDENTIALS_PATH),
            YOUTUBE_SCOPES,
        )
        creds = flow.run_local_server(host="127.0.0.1", port=0, open_browser=True)
        with open(TOKEN_PICKLE_PATH, "wb") as token_file:
            pickle.dump(creds, token_file)
        log("auth", f"Saved {TOKEN_PICKLE_PATH.name}. Base64 it for GitHub secret GOOGLE_TOKEN.")
        return creds
    except Exception as exc:
        raise RuntimeError(f"OAuth flow failed: {exc}") from exc


def get_youtube_service():
    try:
        from googleapiclient.discovery import build
    except ImportError as exc:
        raise RuntimeError("Install dependencies: pip install -r requirements.txt") from exc

    creds = load_credentials_from_pickle()
    try:
        service = build("youtube", "v3", credentials=creds)
        log("auth", "YouTube Data API v3 client ready.")
        return service
    except Exception as exc:
        raise RuntimeError(f"Failed to build YouTube client: {exc}") from exc


def read_title() -> str:
    if not TITLE_PATH.exists():
        raise RuntimeError(f"{TITLE_PATH.name} not found. Run main.py first.")
    topic = TITLE_PATH.read_text(encoding="utf-8").strip()
    if not topic:
        raise RuntimeError("title.txt is empty.")
    return topic


def upload_short(youtube, title: str) -> str:
    from googleapiclient.http import MediaFileUpload

    if not SHORT_PATH.exists():
        raise RuntimeError(f"{SHORT_PATH.name} not found. Run main.py first.")

    log("upload", f"Video file: {SHORT_PATH}")
    video_title = f"{title} #Shorts"
    if len(video_title) > 100:
        video_title = f"{title[:90]} #Shorts"
    log("upload", f"Uploading: {video_title}")

    body = {
        "snippet": {
            "title": video_title,
            "description": DESCRIPTION,
            "categoryId": "27",
        },
        "status": {
            "privacyStatus": "public",
            "selfDeclaredMadeForKids": False,
        },
    }

    try:
        media = MediaFileUpload(
            str(SHORT_PATH),
            mimetype="video/mp4",
            resumable=True,
            chunksize=1024 * 1024,
        )
        request = youtube.videos().insert(
            part="snippet,status",
            body=body,
            media_body=media,
        )

        response = None
        while response is None:
            status, response = request.next_chunk()
            if status:
                progress = int(status.progress() * 100)
                log("upload", f"Upload progress: {progress}%")

        video_id = response.get("id")
        if not video_id:
            raise RuntimeError("Upload succeeded but no video ID returned.")

        log("upload", f"Upload complete: https://www.youtube.com/shorts/{video_id}")
        return video_id
    except Exception as exc:
        raise RuntimeError(f"YouTube upload failed: {exc}") from exc


def cleanup_temp_files() -> None:
    log("cleanup", "Removing generated video files from this Mac...")
    removed = 0

    for path in (VOICE_PATH, SHORT_PATH, LEGACY_SHORT_PATH, TITLE_PATH):
        if not path.exists():
            continue
        try:
            path.unlink()
            removed += 1
            log("cleanup", f"Deleted {path.name}")
        except Exception as exc:
            log("cleanup", f"Could not delete {path.name}: {exc}")

    if CLIPS_DIR.exists():
        try:
            clip_count = sum(1 for item in CLIPS_DIR.rglob("*") if item.is_file())
            shutil.rmtree(CLIPS_DIR)
            removed += clip_count
            log("cleanup", f"Deleted {CLIPS_DIR.name}/ ({clip_count} files)")
        except Exception as exc:
            log("cleanup", f"Could not delete {CLIPS_DIR.name}/: {exc}")

    log("cleanup", f"Cleanup finished ({removed} items removed).")


def run_authenticate() -> int:
    print("=== YouTube OAuth — one-time setup ===", flush=True)
    try:
        run_local_oauth()
        log("done", "Authentication successful. Add base64(token.pickle) as GOOGLE_TOKEN secret.")
        return 0
    except Exception as exc:
        log("error", str(exc))
        return 1


def run_upload() -> int:
    print("=== YouTube Shorts Uploader — starting ===", flush=True)
    try:
        youtube = get_youtube_service()
        title = read_title()
        upload_short(youtube, title)
        cleanup_temp_files()
        log("done", "Pipeline complete.")
        return 0
    except Exception as exc:
        log("error", str(exc))
        return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="YouTube Shorts OAuth and upload")
    parser.add_argument(
        "--authenticate",
        action="store_true",
        help="Run OAuth flow using credentials.json (creates token.pickle)",
    )
    args = parser.parse_args()
    if args.authenticate:
        return run_authenticate()
    return run_upload()


if __name__ == "__main__":
    sys.exit(main())
