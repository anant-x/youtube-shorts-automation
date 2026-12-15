"""
One-time setup instructions:
1. Create free API keys for Groq and Pexels.
2. Add GROQ_API_KEY and PEXELS_API_KEY as GitHub Actions repository secrets.
3. Install ffmpeg on the runner or local machine before running this script.
4. Run `python main.py` to create short.mp4 and title.txt for uploader.py.
"""

from __future__ import annotations

import asyncio
import os
import random
import re
from pathlib import Path
from typing import Iterable

import edge_tts
import requests

try:
    from moviepy import AudioFileClip, VideoFileClip, concatenate_videoclips
except ImportError:  # MoviePy 1.x compatibility.
    from moviepy.editor import AudioFileClip, VideoFileClip, concatenate_videoclips


GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
PEXELS_API_URL = "https://api.pexels.com/videos/search"

NICHES = [
    "psychology facts",
    "history facts",
    "money tips",
    "science facts",
    "life hacks",
]

FALLBACK_TOPICS = [
    "a dark psychology trick most people don't know",
    "why ancient Rome collapsed overnight",
    "the money habit that changed everything",
    "a science fact that breaks your brain",
    "the productivity trick used by billionaires",
    "what your dreams actually mean according to science",
    "the real reason humans need sleep",
    "how the stock market actually works",
    "the habit that doubles your memory",
    "why cold showers change your brain",
]

TTS_VOICES = ["en-US-GuyNeural", "en-US-JasonNeural", "en-GB-RyanNeural"]

BASE_DIR = Path(__file__).resolve().parent
VOICE_FILE = BASE_DIR / "voice.mp3"
OUTPUT_FILE = BASE_DIR / "short.mp4"
TITLE_FILE = BASE_DIR / "title.txt"


def word_count(text: str) -> int:
    return len(re.findall(r"\b[\w'-]+\b", text))


def clean_script_text(text: str) -> str:
    script = text.strip()
    script = re.sub(r"^```(?:text)?", "", script, flags=re.IGNORECASE).strip()
    script = re.sub(r"```$", "", script).strip()
    script = script.strip("\"'")
    script = re.sub(r"^(script|voiceover|shorts script)\s*:\s*", "", script, flags=re.IGNORECASE)
    script = re.sub(r"\s+", " ", script).strip()
    return script


def normalize_script_length(script: str) -> str:
    count = word_count(script)
    if 55 <= count <= 65:
        return script

    words = script.split()
    if count > 65:
        trimmed = " ".join(words[:65]).rstrip(" ,;:")
        if not trimmed.endswith((".", "!", "?")):
            trimmed += "."
        return trimmed

    punchlines = [
        "That tiny detail changes everything you thought was true.",
        "And once you notice it, the pattern becomes impossible to ignore.",
    ]

    expanded = script.rstrip()
    for punchline in punchlines:
        if word_count(expanded) >= 55:
            break
        if expanded and not expanded.endswith((".", "!", "?")):
            expanded += "."
        expanded += " " + punchline

    expanded_words = expanded.split()
    if len(expanded_words) > 65:
        expanded = " ".join(expanded_words[:65]).rstrip(" ,;:")
        if not expanded.endswith((".", "!", "?")):
            expanded += "."

    return expanded


def require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def pick_topic() -> str:
    try:
        from pytrends.request import TrendReq

        niche = random.choice(NICHES)
        print(f"Searching Google Trends niche: {niche}")
        pytrends = TrendReq(hl="en-US", tz=360)

        try:
            pytrends.build_payload([niche], timeframe="now 7-d", geo="US")
            related_queries = pytrends.related_queries()
        except Exception as exc:
            print(f"Google Trends API call failed for niche '{niche}': {exc}")
            raise

        top_queries = related_queries.get(niche, {}).get("top")
        if top_queries is None or top_queries.empty or "query" not in top_queries:
            raise RuntimeError(f"No top Google Trends queries returned for niche '{niche}'.")

        candidates = [
            str(query).strip()
            for query in top_queries["query"].head(5).tolist()
            if str(query).strip()
        ]
        if not candidates:
            raise RuntimeError(f"Google Trends returned empty top query candidates for '{niche}'.")

        return random.choice(candidates)
    except Exception as exc:
        print(f"Pytrends topic selection failed, using fallback topic list: {exc}")
        return random.choice(FALLBACK_TOPICS)


def groq_chat_completion(messages: list[dict[str, str]], api_key: str) -> str:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": "llama3-8b-8192",
        "messages": messages,
        "max_tokens": 200,
        "temperature": 0.9,
    }

    try:
        response = requests.post(GROQ_API_URL, headers=headers, json=payload, timeout=60)
        response.raise_for_status()
        data = response.json()
    except requests.RequestException as exc:
        print(f"Groq API request failed: {exc}")
        raise
    except ValueError as exc:
        print(f"Groq API returned invalid JSON: {exc}")
        raise

    try:
        return data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        print(f"Groq API response did not contain script text: {exc}")
        raise


def generate_script(topic: str) -> str:
    api_key = require_env("GROQ_API_KEY")
    user_prompt = f"""Write a YouTube Shorts script about: {topic}
Rules:
- Exactly 55 to 65 words, not more not less
- First 3 words must be a strong hook
- Never start with Hey guys or Hello
- End with a shocking fact or strong punchline
- Conversational natural tone
- Output ONLY the script text, absolutely nothing else, no labels, no quotes"""

    messages = [
        {"role": "system", "content": "You are a viral YouTube Shorts scriptwriter."},
        {"role": "user", "content": user_prompt},
    ]

    last_script = ""
    for attempt in range(1, 4):
        raw_script = groq_chat_completion(messages, api_key)
        script = clean_script_text(raw_script)
        count = word_count(script)
        print(f"Groq script attempt {attempt}: {count} words.")

        if 55 <= count <= 65:
            return script

        last_script = script
        messages.append({"role": "assistant", "content": script})
        messages.append(
            {
                "role": "user",
                "content": (
                    "Rewrite it now so the final answer is exactly 55 to 65 words. "
                    "Output only the script text."
                ),
            }
        )

    adjusted_script = normalize_script_length(last_script)
    print(f"Script length normalized to {word_count(adjusted_script)} words after retries.")
    return adjusted_script


async def create_voiceover(script: str) -> None:
    voice = random.choice(TTS_VOICES)
    print(f"Selected voice: {voice}")
    try:
        communicate = edge_tts.Communicate(script, voice, rate="+15%")
        await communicate.save(str(VOICE_FILE))
    except Exception as exc:
        print(f"Edge TTS generation failed: {exc}")
        raise


def pexels_search(query: str, api_key: str) -> dict:
    headers = {"Authorization": api_key}
    params = {"query": query, "per_page": 6, "orientation": "portrait"}
    try:
        response = requests.get(PEXELS_API_URL, headers=headers, params=params, timeout=45)
        response.raise_for_status()
        return response.json()
    except requests.RequestException as exc:
        print(f"Pexels Videos API search failed for query '{query}': {exc}")
        raise
    except ValueError as exc:
        print(f"Pexels Videos API returned invalid JSON for query '{query}': {exc}")
        raise


def choose_video_file(video: dict) -> str | None:
    files = video.get("video_files", [])
    mp4_files = [
        item
        for item in files
        if item.get("file_type") == "video/mp4" and item.get("link") and item.get("width") and item.get("height")
    ]
    if not mp4_files:
        return None

    portrait_files = [item for item in mp4_files if int(item["height"]) >= int(item["width"])]
    candidates = portrait_files or mp4_files

    def score(item: dict) -> tuple[int, int, int]:
        width = int(item.get("width", 0))
        height = int(item.get("height", 0))
        width_penalty = 0 if width >= 1080 else 1
        height_distance = abs(height - 1920)
        quality_penalty = 0 if 1280 <= height <= 2560 else 1
        return (width_penalty, quality_penalty, height_distance)

    return sorted(candidates, key=score)[0]["link"]


def download_video(url: str, destination: Path) -> bool:
    try:
        with requests.get(url, stream=True, timeout=(15, 180)) as response:
            response.raise_for_status()
            with destination.open("wb") as file:
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    if chunk:
                        file.write(chunk)
    except requests.RequestException as exc:
        print(f"Pexels video download failed for {destination.name}: {exc}")
        return False
    except OSError as exc:
        print(f"Could not save downloaded video {destination.name}: {exc}")
        return False

    return destination.exists() and destination.stat().st_size > 0


def fetch_stock_footage(topic: str) -> list[Path]:
    api_key = require_env("PEXELS_API_KEY")
    query = " ".join(topic.split()[:3]).strip() or "facts"
    data = pexels_search(query, api_key)

    videos = data.get("videos", [])
    if not isinstance(videos, list):
        raise RuntimeError("Pexels Videos API response did not include a videos list.")

    downloaded: list[Path] = []
    for video in videos:
        if len(downloaded) >= 5:
            break

        video_url = choose_video_file(video)
        if not video_url:
            print("Skipping Pexels result with no valid MP4 video file.")
            continue

        destination = BASE_DIR / f"clip_{len(downloaded)}.mp4"
        print(f"Downloading stock clip {len(downloaded) + 1}/5...")
        if download_video(video_url, destination):
            downloaded.append(destination)

    if not downloaded:
        raise RuntimeError("No valid stock footage could be downloaded from Pexels.")

    print(f"Downloaded {len(downloaded)} stock clips.")
    return downloaded


def clip_resized(clip, **kwargs):
    if hasattr(clip, "resized"):
        return clip.resized(**kwargs)
    return clip.resize(**kwargs)


def clip_cropped(clip, **kwargs):
    if hasattr(clip, "cropped"):
        return clip.cropped(**kwargs)
    return clip.crop(**kwargs)


def clip_subclipped(clip, start: float, end: float):
    if hasattr(clip, "subclipped"):
        return clip.subclipped(start, end)
    return clip.subclip(start, end)


def clip_with_audio(clip, audio):
    if hasattr(clip, "with_audio"):
        return clip.with_audio(audio)
    return clip.set_audio(audio)


def close_all(clips: Iterable) -> None:
    for clip in clips:
        try:
            clip.close()
        except Exception:
            pass


def prepare_vertical_clip(path: Path):
    clip = VideoFileClip(str(path))
    clip = clip_resized(clip, height=1920)
    width, height = clip.size

    if width < 1080:
        clip = clip_resized(clip, width=1080)
        width, height = clip.size

    return clip_cropped(
        clip,
        x_center=width / 2,
        y_center=height / 2,
        width=1080,
        height=1920,
    )


def assemble_video(clip_paths: list[Path]) -> None:
    if not VOICE_FILE.exists():
        raise RuntimeError("voice.mp3 was not created, so video assembly cannot continue.")

    audio = None
    final_video = None
    timeline = []
    opened_clips = []

    try:
        audio = AudioFileClip(str(VOICE_FILE))
        audio_duration = float(audio.duration)
        if audio_duration <= 0:
            raise RuntimeError("Generated voiceover has no measurable duration.")

        print(f"Voiceover duration: {audio_duration:.2f} seconds.")
        prepared_clips = [prepare_vertical_clip(path) for path in clip_paths]
        opened_clips.extend(prepared_clips)

        remaining = audio_duration
        clip_index = 0
        skipped_clips = 0
        while remaining > 0.05:
            source = prepared_clips[clip_index % len(prepared_clips)]
            source_duration = float(source.duration or 0)
            if source_duration <= 0.05:
                skipped_clips += 1
                if skipped_clips >= len(prepared_clips):
                    raise RuntimeError("All downloaded clips had unusable durations.")
                clip_index += 1
                continue

            usable_duration = min(source_duration, remaining)
            timeline.append(clip_subclipped(source, 0, usable_duration))
            remaining -= usable_duration
            clip_index += 1

        video = concatenate_videoclips(timeline, method="compose")
        if float(video.duration) > audio_duration:
            video = clip_subclipped(video, 0, audio_duration)

        final_video = clip_with_audio(video, audio)
        final_video.write_videofile(
            str(OUTPUT_FILE),
            fps=30,
            codec="libx264",
            audio_codec="aac",
            logger=None,
        )
    except Exception as exc:
        print(f"MoviePy video assembly failed: {exc}")
        raise
    finally:
        close_all([final_video, audio, *timeline, *opened_clips])


def cleanup_temp_assets() -> None:
    for path in BASE_DIR.glob("clip_*.mp4"):
        try:
            path.unlink()
            print(f"Deleted temporary file: {path.name}")
        except OSError as exc:
            print(f"Could not delete temporary file {path.name}: {exc}")

    if VOICE_FILE.exists():
        try:
            VOICE_FILE.unlink()
            print("Deleted temporary file: voice.mp3")
        except OSError as exc:
            print(f"Could not delete voice.mp3: {exc}")


def run() -> None:
    print("Step 1: Picking topic...")
    topic = pick_topic()
    print(f"Selected topic: {topic}")

    print("Step 2: Writing script...")
    script = generate_script(topic)
    print(f"Final script ({word_count(script)} words): {script}")

    print("Step 3: Generating voiceover...")
    asyncio.run(create_voiceover(script))

    print("Step 4: Fetching stock footage...")
    clip_paths = fetch_stock_footage(topic)

    print("Step 5: Assembling video...")
    assemble_video(clip_paths)

    print("Step 6: Saving title...")
    TITLE_FILE.write_text(topic, encoding="utf-8")
    print("Saved title.txt.")

    print("Step 7: Cleaning up temporary files...")
    cleanup_temp_assets()

    print("Done: short.mp4 and title.txt are ready for upload.")


if __name__ == "__main__":
    run()
