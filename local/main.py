# One-time setup:
# 1. Put GROQ_API_KEY, PIXABAY_API_KEY, and PEXELS_API_KEY in .env (Pixabay first, Pexels fallback).
#    Optional: FISH_AUDIO_VOICE_ID for a specific Fish voice model.
#    See uploader.py for YouTube OAuth.
# 2. pip install -r requirements.txt  &&  install ffmpeg.
# 3. python uploader.py --authenticate  (once) → token.pickle
#
# One command (create + upload):
#   python main.py
#   python main.py --topic "Why octopuses have three hearts"
#
# Create video only (no upload):
#   python main.py --create-only
#
# GitHub Actions runs the same full pipeline automatically every day at 14:00 UTC.

import argparse
import asyncio
import os
import random
import re
import time
import subprocess
import sys
from pathlib import Path

import edge_tts
import requests

# Clear broken proxy vars so requests / pytrends can reach APIs
for _proxy in (
    "http_proxy",
    "https_proxy",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "all_proxy",
):
    os.environ.pop(_proxy, None)

WORK_DIR = Path(__file__).resolve().parent
SHORT_PATH = WORK_DIR / "short.mp4"
TITLE_PATH = WORK_DIR / "title.txt"
VOICE_PATH = WORK_DIR / "voice.mp3"
CLIPS_DIR = WORK_DIR / "clips"

NICHES = [
    "psychology facts",
    "history facts",
    "money tips",
    "science facts",
    "life hacks",
]

FALLBACK_TOPICS = [
    "Why your brain deletes childhood memories",
    "The Roman emperor who made his horse a senator",
    "Compound interest explained in 60 seconds",
    "Octopuses have three hearts and blue blood",
    "The 2-minute rule that beats procrastination",
    "Cleopatra lived closer to the Moon landing than the pyramids",
    "Hidden fees banks never mention",
    "Bananas are berries but strawberries are not",
    "Why cold showers boost dopamine",
    "The Viking who discovered America before Columbus",
]

EDGE_TTS_VOICES = [
    "en-US-GuyNeural",
    "en-US-JasonNeural",
    "en-GB-RyanNeural",
]

FISH_AUDIO_TTS_URL = "https://api.fish.audio/v1/tts"
FISH_AUDIO_MODEL = "s2-pro"

GROQ_MODEL = "llama3-8b-8192"
GROQ_MODEL_FALLBACKS = ["llama-3.1-8b-instant", "llama-3.3-70b-versatile"]
CLIP_COUNT = 5
TARGET_W, TARGET_H = 1080, 1920
FPS = 30


def load_dotenv() -> None:
    """Load KEY=value lines from .env into os.environ (local runs, no extra package)."""
    env_path = WORK_DIR / ".env"
    if not env_path.is_file():
        return
    try:
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value
        print("[env] Loaded variables from .env", flush=True)
    except Exception as exc:
        print(f"[env] Could not read .env ({exc}); using existing environment.", flush=True)


def log(step: str, message: str) -> None:
    print(f"[{step}] {message}", flush=True)


def has_audio_stream(path: Path) -> bool:
    """Return True if media file contains at least one audio stream."""
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "a",
                "-show_entries",
                "stream=index",
                "-of",
                "csv=p=0",
                str(path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        return result.returncode == 0 and bool(result.stdout.strip())
    except Exception:
        return False


def mux_audio_with_ffmpeg(video_path: Path, audio_path: Path, output_path: Path) -> None:
    """
    Hard fallback when moviepy output is missing audio:
    copy video stream and mux external voice track as AAC.
    """
    temp_out = output_path.with_name(f"{output_path.stem}.muxed.mp4")
    if temp_out.exists():
        temp_out.unlink()
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(video_path),
        "-i",
        str(audio_path),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-shortest",
        str(temp_out),
    ]
    completed = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        raise RuntimeError(
            f"ffmpeg mux fallback failed (exit {completed.returncode}): {completed.stderr[-500:]}"
        )
    temp_out.replace(output_path)


def pick_trending_topic() -> str:
    log("1", "Picking trending topic via pytrends...")
    try:
        from pytrends.request import TrendReq

        pytrends = TrendReq(hl="en-US", tz=360)
        niche = random.choice(NICHES)
        pytrends.build_payload([niche], timeframe="now 7-d", geo="US")
        related = pytrends.related_queries()
        queries = related.get(niche, {}).get("top")
        if queries is not None and not queries.empty:
            topic = str(queries.iloc[0]["query"]).strip()
            if topic:
                log("1", f"Trending topic from pytrends: {topic}")
                return topic
        rising = related.get(niche, {}).get("rising")
        if rising is not None and not rising.empty:
            topic = str(rising.iloc[0]["query"]).strip()
            if topic:
                log("1", f"Rising topic from pytrends: {topic}")
                return topic
        log("1", "pytrends returned no queries; using niche as topic.")
        return niche.title()
    except Exception as exc:
        log("1", f"pytrends failed ({exc}); using fallback topic list.")
        topic = random.choice(FALLBACK_TOPICS)
        log("1", f"Fallback topic: {topic}")
        return topic


def generate_script(topic: str) -> str:
    log("2", "Generating script with Groq API...")
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError("GROQ_API_KEY environment variable is not set.")

    prompt = (
        f"Write a YouTube Shorts voiceover script about: {topic}\n\n"
        "Rules:\n"
        "- Exactly 55-65 words\n"
        "- Hook must be in the first 3 words\n"
        "- No 'hey guys' or similar intros\n"
        "- End with a shocking fact or punchline\n"
        "- Output ONLY the script text, no labels or quotes"
    )

    models = [GROQ_MODEL, *GROQ_MODEL_FALLBACKS]
    last_error = None
    for model in models:
        try:
            log("2", f"Trying Groq model: {model}")
            response = requests.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.9,
                    "max_tokens": 300,
                },
                timeout=60,
            )
            response.raise_for_status()
            data = response.json()
            script = data["choices"][0]["message"]["content"].strip()
            script = re.sub(r'^["\']|["\']$', "", script)
            word_count = len(script.split())
            log("2", f"Script generated with {model} ({word_count} words).")
            return script
        except Exception as exc:
            last_error = exc
            log("2", f"Groq model {model} failed ({exc}).")

    log("2", f"All Groq models failed ({last_error}); using fallback script.")
    return (
        f"Stop scrolling. {topic} will change how you see the world. "
        "Most people never learn this, but the evidence is everywhere once you notice. "
        "Scientists and historians keep finding new proof every year. "
        "Share this with someone who needs to hear it today. "
        "Here's the part that shocks everyone: the truth was hidden in plain sight all along."
    )


async def _edge_tts_synthesize(script: str, output_path: Path, voice: str) -> None:
    communicate = edge_tts.Communicate(script, voice, rate="+10%")
    await communicate.save(str(output_path))


def _edge_tts_fallback(clean_script: str) -> Path:
    """Free fallback when Fish Audio is unavailable."""
    log("3", "Fish Audio unavailable; falling back to edge-tts...")
    voices = EDGE_TTS_VOICES[:]
    random.shuffle(voices)
    last_error = None
    for voice in voices:
        for attempt in range(1, 4):
            try:
                if VOICE_PATH.exists():
                    VOICE_PATH.unlink()
                asyncio.run(_edge_tts_synthesize(clean_script, VOICE_PATH, voice))
                if VOICE_PATH.stat().st_size == 0 or not has_audio_stream(VOICE_PATH):
                    raise RuntimeError("edge-tts output has no audio stream")
                log("3", f"Voice saved via edge-tts ({voice}).")
                return VOICE_PATH
            except Exception as exc:
                last_error = exc
                log("3", f"edge-tts attempt {attempt}/3 ({voice}) failed ({exc}).")
                time.sleep(1.2 * attempt)
    raise RuntimeError(f"edge-tts fallback failed: {last_error}")


def _fish_audio_synthesize(clean_script: str, api_key: str) -> Path:
    """Synthesize speech via Fish Audio REST API (realistic voice)."""
    voice_id = os.environ.get("FISH_AUDIO_VOICE_ID", "").strip()
    payload = {
        "text": clean_script,
        "format": "mp3",
        "normalize": True,
        "latency": "balanced",
    }
    if voice_id:
        payload["reference_id"] = voice_id

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "model": os.environ.get("FISH_AUDIO_MODEL", FISH_AUDIO_MODEL),
    }

    last_error = None
    for attempt in range(1, 4):
        try:
            if VOICE_PATH.exists():
                VOICE_PATH.unlink()
            response = requests.post(
                FISH_AUDIO_TTS_URL,
                headers=headers,
                json=payload,
                timeout=120,
            )
            if response.status_code == 402:
                raise RuntimeError(
                    "Fish Audio insufficient balance — add credits at https://fish.audio"
                )
            if response.status_code in (401, 403):
                raise RuntimeError(f"Fish Audio auth failed: {response.text[:300]}")
            response.raise_for_status()
            content_type = response.headers.get("Content-Type", "")
            if "json" in content_type and response.text.strip().startswith("{"):
                raise RuntimeError(f"Fish Audio error response: {response.text[:300]}")
            VOICE_PATH.write_bytes(response.content)
            if VOICE_PATH.stat().st_size == 0:
                raise RuntimeError("Fish Audio returned empty audio")
            if not has_audio_stream(VOICE_PATH):
                raise RuntimeError("Fish Audio output has no readable audio stream")
            voice_label = voice_id or "default"
            log("3", f"Voice saved to {VOICE_PATH} (Fish Audio, voice {voice_label}).")
            return VOICE_PATH
        except Exception as exc:
            last_error = exc
            log("3", f"Fish Audio attempt {attempt}/3 failed ({exc}).")
            time.sleep(1.5 * attempt)
    raise RuntimeError(f"Fish Audio TTS failed after retries: {last_error}")


def text_to_speech(script: str) -> Path:
    log("3", "Converting script to realistic speech with Fish Audio...")
    clean_script = re.sub(r"\s+", " ", script).strip()
    if not clean_script:
        raise RuntimeError("Script is empty after cleanup; cannot synthesize speech.")

    api_key = os.environ.get("FISH_AUDIO_API_KEY")
    if not api_key:
        log("3", "FISH_AUDIO_API_KEY not set; using edge-tts.")
        return _edge_tts_fallback(clean_script)

    try:
        return _fish_audio_synthesize(clean_script, api_key)
    except Exception as exc:
        log("3", f"Fish Audio failed ({exc}).")
        return _edge_tts_fallback(clean_script)


def topic_keywords(topic: str) -> str:
    words = re.sub(r"[^\w\s]", "", topic).split()
    return " ".join(words[:4]) if words else "facts"


def _prepare_clips_dir() -> None:
    CLIPS_DIR.mkdir(exist_ok=True)
    for stale in CLIPS_DIR.glob("clip_*.mp4"):
        try:
            stale.unlink()
        except Exception:
            pass


def _download_clip_urls(urls: list[str], source: str) -> list[Path]:
    downloaded: list[Path] = []
    for index, url in enumerate(urls[:CLIP_COUNT]):
        dest = CLIPS_DIR / f"clip_{index}.mp4"
        try:
            clip_resp = requests.get(url, timeout=120)
            clip_resp.raise_for_status()
            dest.write_bytes(clip_resp.content)
            downloaded.append(dest)
            log("4", f"Downloaded {source} clip {index + 1}/{CLIP_COUNT}: {dest.name}")
        except Exception as exc:
            log("4", f"Failed to download {source} clip {index}: {exc}")
    return downloaded


def _pixabay_portrait_url(hit: dict) -> str | None:
    """Pick best portrait MP4 URL from a Pixabay video hit."""
    videos = hit.get("videos") or {}
    candidates = []
    for size in ("large", "medium", "small", "tiny"):
        info = videos.get(size) or {}
        url = info.get("url")
        width = int(info.get("width") or 0)
        height = int(info.get("height") or 0)
        if url and height >= width and height > 0:
            candidates.append((height, url))
    if candidates:
        return max(candidates)[1]
    for size in ("medium", "small", "large", "tiny"):
        info = videos.get(size) or {}
        url = info.get("url")
        if url:
            return url
    return None


def _search_pixabay_videos(api_key: str, search_query: str) -> list[str]:
    response = requests.get(
        "https://pixabay.com/api/videos/",
        params={
            "key": api_key,
            "q": search_query,
            "orientation": "vertical",
            "video_type": "film",
            "per_page": CLIP_COUNT,
            "safesearch": "true",
        },
        timeout=60,
    )
    response.raise_for_status()
    hits = response.json().get("hits", [])
    urls = []
    for hit in hits:
        url = _pixabay_portrait_url(hit)
        if url:
            urls.append(url)
    return urls


def _search_pexels_videos(api_key: str, search_query: str) -> list[str]:
    response = requests.get(
        "https://api.pexels.com/videos/search",
        headers={"Authorization": api_key},
        params={
            "query": search_query,
            "orientation": "portrait",
            "per_page": CLIP_COUNT,
            "size": "medium",
        },
        timeout=60,
    )
    response.raise_for_status()
    videos = response.json().get("videos", [])
    urls = []
    for video in videos:
        files = video.get("video_files", [])
        portrait_files = [f for f in files if f.get("height", 0) >= f.get("width", 0)]
        candidates = portrait_files or files
        if not candidates:
            continue
        best = max(candidates, key=lambda f: f.get("height", 0))
        link = best.get("link")
        if link:
            urls.append(link)
    return urls


def fetch_stock_clips(topic: str) -> list[Path]:
    log("4", "Fetching portrait stock clips (Pixabay → Pexels fallback)...")
    _prepare_clips_dir()
    query = topic_keywords(topic)
    urls: list[str] = []

    pixabay_key = os.environ.get("PIXABAY_API_KEY")
    if pixabay_key:
        try:
            urls = _search_pixabay_videos(pixabay_key, query)
            if urls:
                log("4", f"Pixabay returned {len(urls)} clips for '{query}'.")
            else:
                log("4", f"Pixabay returned no clips for '{query}'; trying 'nature'.")
                urls = _search_pixabay_videos(pixabay_key, "nature")
        except Exception as exc:
            log("4", f"Pixabay search failed ({exc}).")
    else:
        log("4", "PIXABAY_API_KEY not set; skipping Pixabay.")

    if len(urls) < CLIP_COUNT:
        pexels_key = os.environ.get("PEXELS_API_KEY")
        if pexels_key:
            need = CLIP_COUNT - len(urls)
            log("4", f"Need {need} more clips; querying Pexels...")
            try:
                extra = _search_pexels_videos(pexels_key, query)
                if not extra:
                    extra = _search_pexels_videos(pexels_key, "nature")
                for url in extra:
                    if url not in urls:
                        urls.append(url)
                    if len(urls) >= CLIP_COUNT:
                        break
            except Exception as exc:
                log("4", f"Pexels search failed ({exc}).")
        elif len(urls) < CLIP_COUNT:
            raise RuntimeError(
                "Not enough clips. Set PIXABAY_API_KEY and/or PEXELS_API_KEY in environment."
            )

    if not urls:
        raise RuntimeError("No portrait stock clips found from Pixabay or Pexels.")

    source = "Pixabay" if pixabay_key and urls else "Pexels"
    downloaded = _download_clip_urls(urls, source)
    if not downloaded:
        raise RuntimeError("Could not download any stock clips.")
    return downloaded


def _import_moviepy():
    try:
        from moviepy.editor import AudioFileClip, VideoFileClip, concatenate_videoclips

        return AudioFileClip, VideoFileClip, concatenate_videoclips, 1
    except ImportError:
        from moviepy import AudioFileClip, VideoFileClip, concatenate_videoclips

        return AudioFileClip, VideoFileClip, concatenate_videoclips, 2


def _clip_resize(clip, *, height=None, width=None, version: int):
    if version == 2:
        if height is not None:
            return clip.resized(height=height)
        return clip.resized(width=width)
    if height is not None:
        return clip.resize(height=height)
    return clip.resize(width=width)


def _clip_crop(clip, *, x1: int, width: int, version: int):
    if version == 2:
        return clip.cropped(x1=x1, width=width)
    return clip.crop(x1=x1, width=width)


def _clip_subclip(clip, start: float, end: float, version: int):
    if version == 2:
        return clip.subclipped(start, end)
    return clip.subclip(start, end)


def _clip_set_audio(video, audio, version: int):
    if version == 2:
        return video.with_audio(audio)
    return video.set_audio(audio)


def resize_to_portrait(clip, version: int, target_w: int = TARGET_W, target_h: int = TARGET_H):
    clip = _clip_resize(clip, height=target_h, version=version)
    if clip.w < target_w:
        clip = _clip_resize(clip, width=target_w, version=version)
    x_center = clip.w / 2
    x1 = int(x_center - target_w / 2)
    return _clip_crop(clip, x1=x1, width=target_w, version=version)


def assemble_video(clip_paths: list[Path], audio_path: Path, output_path: Path) -> None:
    log("5", "Assembling 9:16 vertical video with moviepy...")
    AudioFileClip, VideoFileClip, concatenate_videoclips, mp_version = _import_moviepy()

    audio = AudioFileClip(str(audio_path))
    target_duration = audio.duration
    log("5", f"Target duration: {target_duration:.2f}s")

    processed = []
    video = None
    try:
        for path in clip_paths:
            clip = VideoFileClip(str(path))
            clip = resize_to_portrait(clip, mp_version)
            if clip.duration > 8:
                # Avoid EOF decode edge at exact final frame on some Pexels files.
                clip = _clip_subclip(clip, 0, 7.95, mp_version)
            processed.append(clip)

        if not processed:
            raise RuntimeError("No valid clips to assemble.")

        segments = []
        total = 0.0
        idx = 0
        while total < target_duration and idx < 500:
            clip = processed[idx % len(processed)]
            remaining = target_duration - total
            use_duration = min(clip.duration, remaining)
            segment = _clip_subclip(clip, 0, use_duration, mp_version)
            segments.append(segment)
            total += segment.duration
            idx += 1

        concat_kwargs = {"method": "compose"} if mp_version == 1 else {}
        video = concatenate_videoclips(segments, **concat_kwargs)
        if video.duration > target_duration:
            video = _clip_subclip(video, 0, target_duration, mp_version)
        video = _clip_set_audio(video, audio, mp_version)

        log("5", f"Exporting {output_path} at {FPS}fps...")
        video.write_videofile(
            str(output_path),
            fps=FPS,
            codec="libx264",
            audio_codec="aac",
            preset="medium",
            threads=4,
            logger=None,
        )
        log("5", "Video export complete.")
        if not has_audio_stream(output_path):
            log("5", "MoviePy output missing audio stream; applying ffmpeg mux fallback...")
            mux_audio_with_ffmpeg(output_path, audio_path, output_path)
            if not has_audio_stream(output_path):
                raise RuntimeError("Final video still has no audio stream after fallback mux.")
            log("5", "ffmpeg mux fallback restored audio stream.")
    except Exception as exc:
        raise RuntimeError(f"Video assembly failed: {exc}") from exc
    finally:
        audio.close()
        if video is not None:
            try:
                video.close()
            except Exception:
                pass
        for clip in processed:
            try:
                clip.close()
            except Exception:
                pass


def save_title(topic: str) -> None:
    log("6", f"Saving topic to {TITLE_PATH}...")
    TITLE_PATH.write_text(topic.strip(), encoding="utf-8")
    log("6", "Title saved.")


def run_create_pipeline(topic: str | None = None) -> str:
    """Create short.mp4 and title.txt. Returns the topic used."""
    if topic:
        topic = topic.strip()
        log("1", f"Using custom topic: {topic}")
    else:
        topic = pick_trending_topic()
    script = generate_script(topic)
    print(f"[script] {script}\n", flush=True)
    text_to_speech(script)
    clips = fetch_stock_clips(topic)
    assemble_video(clips, VOICE_PATH, SHORT_PATH)
    save_title(topic)
    return topic


def main() -> int:
    load_dotenv()

    parser = argparse.ArgumentParser(
        description="Create and optionally upload a YouTube Short (one command)."
    )
    parser.add_argument(
        "--create-only",
        action="store_true",
        help="Only build short.mp4; do not upload to YouTube",
    )
    parser.add_argument(
        "--topic",
        metavar="TEXT",
        help="Skip pytrends; use this topic for the short",
    )
    args = parser.parse_args()

    print("=== YouTube Shorts — full pipeline ===", flush=True)
    try:
        run_create_pipeline(args.topic)
        log("done", f"Created {SHORT_PATH.name} and {TITLE_PATH.name}.")

        if args.create_only:
            log("done", "Skipped upload (--create-only). Run: python main.py")
            return 0

        log("7", "Starting YouTube upload...")
        from uploader import run_upload

        return run_upload()
    except Exception as exc:
        log("error", str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
