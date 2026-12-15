"""
One-time setup instructions:
1. Create OAuth credentials for the YouTube Data API v3 in Google Cloud.
2. Generate token.pickle locally with upload permissions for the target YouTube channel.
3. Base64 encode token.pickle and save it as the GOOGLE_TOKEN GitHub Actions secret.
4. The workflow decodes GOOGLE_TOKEN into token.pickle before running this uploader.
"""

from __future__ import annotations

import base64
import os
import pickle
from pathlib import Path

from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload


BASE_DIR = Path(__file__).resolve().parent
TOKEN_FILE = BASE_DIR / "token.pickle"
VIDEO_FILE = BASE_DIR / "short.mp4"
TITLE_FILE = BASE_DIR / "title.txt"


def ensure_token_file() -> None:
    if TOKEN_FILE.exists():
        return

    encoded_token = os.environ.get("GOOGLE_TOKEN")
    if not encoded_token:
        raise RuntimeError("token.pickle is missing and GOOGLE_TOKEN environment variable was not provided.")

    try:
        TOKEN_FILE.write_bytes(base64.b64decode(encoded_token))
        print("Decoded GOOGLE_TOKEN into token.pickle.")
    except Exception as exc:
        print(f"Could not decode GOOGLE_TOKEN into token.pickle: {exc}")
        raise


def load_credentials():
    ensure_token_file()
    try:
        with TOKEN_FILE.open("rb") as token:
            credentials = pickle.load(token)
    except Exception as exc:
        print(f"Could not load YouTube OAuth2 credentials from token.pickle: {exc}")
        raise

    if credentials and credentials.expired and credentials.refresh_token:
        try:
            print("Refreshing expired YouTube OAuth2 credentials...")
            credentials.refresh(Request())
            with TOKEN_FILE.open("wb") as token:
                pickle.dump(credentials, token)
        except Exception as exc:
            print(f"YouTube OAuth2 credential refresh failed: {exc}")
            raise

    if not credentials or not credentials.valid:
        raise RuntimeError("YouTube OAuth2 credentials are invalid and could not be refreshed.")

    return credentials


def build_youtube_client(credentials):
    try:
        return build("youtube", "v3", credentials=credentials)
    except Exception as exc:
        print(f"Could not build YouTube API client: {exc}")
        raise


def read_title() -> str:
    if not TITLE_FILE.exists():
        raise RuntimeError("title.txt is missing. Run main.py before uploader.py.")
    title = TITLE_FILE.read_text(encoding="utf-8").strip()
    if not title:
        raise RuntimeError("title.txt is empty. Cannot upload a video without a title.")
    return title


def cleanup_uploaded_files() -> None:
    for path in (VIDEO_FILE, TITLE_FILE):
        if path.exists():
            try:
                path.unlink()
                print(f"Deleted uploaded artifact: {path.name}")
            except OSError as exc:
                print(f"Could not delete {path.name} after upload: {exc}")


def upload() -> None:
    print("Loading YouTube OAuth2 credentials...")
    credentials = load_credentials()

    print("Building YouTube API client...")
    youtube = build_youtube_client(credentials)

    if not VIDEO_FILE.exists():
        raise RuntimeError("short.mp4 is missing. Run main.py before uploader.py.")

    title = read_title()
    print(f"Uploading video: {title} #Shorts")

    request_body = {
        "snippet": {
            "title": f"{title} #Shorts",
            "description": "Follow for daily facts!\n\n#shorts #facts #viral #trending #youtube",
            "tags": ["shorts", "facts", "viral", "trending", "educational"],
            "categoryId": "22",
        },
        "status": {
            "privacyStatus": "public",
            "selfDeclaredMadeForKids": False,
        },
    }

    media = MediaFileUpload(str(VIDEO_FILE), mimetype="video/mp4", chunksize=-1, resumable=True)

    try:
        upload_request = youtube.videos().insert(
            part="snippet,status",
            body=request_body,
            media_body=media,
        )
    except Exception as exc:
        print(f"Could not create YouTube upload request: {exc}")
        raise

    response = None
    try:
        while response is None:
            status, response = upload_request.next_chunk()
            if status:
                print(f"YouTube upload progress: {int(status.progress() * 100)}%")
    except HttpError as exc:
        print(f"YouTube API upload failed: {exc}")
        raise
    except Exception as exc:
        print(f"YouTube upload failed: {exc}")
        raise

    video_id = response.get("id")
    if not video_id:
        raise RuntimeError(f"YouTube upload response did not include a video ID: {response}")

    video_url = f"https://www.youtube.com/watch?v={video_id}"
    print(f"Uploaded video URL: {video_url}")

    cleanup_uploaded_files()


if __name__ == "__main__":
    upload()
