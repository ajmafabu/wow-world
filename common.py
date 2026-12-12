"""
common.py - shared helpers for the Wow World autobot.

- Loads settings from .env (on your PC) or from GitHub Secrets (on GitHub).
- Talks to Gemini (tries several models, one after another).
- Talks to Telegram.
- Makes the YouTube client.
- Holds the channel settings (publish times, voice, colours).
"""

import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

# ---------------------------------------------------------------------------
# Folders
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"     # news.json, history.json
WORK = ROOT / "work"     # temporary files while making a video
OUT = ROOT / "out"       # finished videos
MUSIC = ROOT / "brand" / "music"  # optional background music (NOT in the public repo)

for _d in (DATA, WORK, OUT):
    _d.mkdir(exist_ok=True)


# ---------------------------------------------------------------------------
# Settings (.env on PC, GitHub Secrets on GitHub)
# ---------------------------------------------------------------------------
def _load_env_file():
    p = ROOT / ".env"
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env_file()


def env(name, default=None, required=False):
    value = os.environ.get(name, default)
    if required and not value:
        raise RuntimeError(
            f"Missing setting: {name}. Add it to your .env file (PC) or GitHub Secrets."
        )
    return value


# ---------------------------------------------------------------------------
# Channel settings
# ---------------------------------------------------------------------------
CHANNEL_NAME = "Wow World Daily"
CHANNEL_ID = "UCCQ7BGf8cTHebw7HZJ5Gd4w"
WEBSITE = "https://ajmafabu.github.io/wow-world/"

# 6 Shorts a day, one from each series: (series, publish time in India time)
SLOTS = [
    ("cost", "06:30"),     # How much does it cost?
    ("richnormal", "09:30"),  # Rich vs Normal
    ("dollar", "12:30"),   # What $1 buys in different countries
    ("strange", "15:30"),  # Strangest laws or places
    ("whatif", "18:30"),   # What if...?
    ("viral", "21:30"),    # Viral story of the day
]

CATEGORY_LABEL = {
    "cost": "How Much Does It Cost?",
    "richnormal": "Rich vs Normal",
    "dollar": "What $1 Buys",
    "strange": "Strangest in the World",
    "whatif": "What If...?",
    "viral": "Viral Story of the Day",
}

# Which news feeds each series may use (None = Gemini's own well-known topics)
SERIES_FEEDS = {
    "cost": "luxury",
    "richnormal": None,
    "dollar": None,
    "strange": "facts",
    "whatif": None,
    "viral": "viral",
}

VOICE = env("VOICE", "en-US-AndrewMultilingualNeural")
VOICE_RATE = env("VOICE_RATE", "+8%")

YOUTUBE_CATEGORY_ID = "24"  # Entertainment

IST = timezone(timedelta(hours=5, minutes=30))


def now_ist():
    return datetime.now(IST)


def now_utc():
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Gemini
# ---------------------------------------------------------------------------
DEFAULT_MODELS = "gemini-2.5-flash,gemini-2.5-flash-lite,gemini-2.0-flash"


def parse_json(text):
    """Read JSON from Gemini's answer, even if it is wrapped in ```json fences."""
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=-1)
        end = max(text.rfind("}"), text.rfind("]"))
        if start >= 0 and end > start:
            return json.loads(text[start:end + 1])
        raise ValueError("Gemini did not return valid JSON")


def gemini(prompt, want_json=True, temperature=0.9):
    """Ask Gemini. Tries each model in GEMINI_MODELS until one works.
    No hidden retries: each model is tried once, 180 second timeout."""
    key = env("GEMINI_API_KEY", required=True)
    models = [m.strip() for m in env("GEMINI_MODELS", DEFAULT_MODELS).split(",") if m.strip()]
    last_error = None
    for model in models:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        body = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": temperature},
        }
        if want_json:
            body["generationConfig"]["responseMimeType"] = "application/json"
        try:
            r = requests.post(url, headers={"x-goog-api-key": key}, json=body, timeout=180)
        except requests.RequestException as e:
            last_error = f"{model}: {type(e).__name__}"
            continue
        if r.status_code != 200:
            last_error = f"{model}: HTTP {r.status_code} {r.text[:200]}"
            continue
        try:
            parts = r.json()["candidates"][0]["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        except (KeyError, IndexError, ValueError):
            last_error = f"{model}: empty answer"
            continue
        if not want_json:
            return text
        try:
            return parse_json(text)
        except ValueError:
            last_error = f"{model}: answer was not valid JSON"
            continue
    raise RuntimeError(f"All Gemini models failed. Last error: {last_error}")


# ---------------------------------------------------------------------------
# Telegram
# ---------------------------------------------------------------------------
def tg(method, data=None, files=None, timeout=120):
    token = env("TELEGRAM_BOT_TOKEN", required=True)
    r = requests.post(
        f"https://api.telegram.org/bot{token}/{method}",
        data=data, files=files, timeout=timeout,
    )
    try:
        result = r.json()
    except ValueError:
        result = {"ok": False, "description": f"HTTP {r.status_code}"}
    if not result.get("ok"):
        # Never print the URL: it contains the bot token.
        print(f"Telegram {method} failed: {result.get('description')}")
    return result


def tg_text(text, reply_markup=None):
    data = {
        "chat_id": env("TELEGRAM_CHAT_ID", required=True),
        "text": text[:4000],
        "disable_web_page_preview": "true",
    }
    if reply_markup:
        data["reply_markup"] = json.dumps(reply_markup)
    return tg("sendMessage", data)


def tg_safe(text):
    """Send a Telegram message, but never crash if Telegram is not set up."""
    try:
        tg_text(text)
    except Exception as e:  # noqa: BLE001
        print(f"(Could not send Telegram message: {e})")


# ---------------------------------------------------------------------------
# YouTube
# ---------------------------------------------------------------------------
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]


def youtube():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    raw = env("YT_TOKEN_JSON")
    if raw:
        info = json.loads(raw)
    else:
        token_file = ROOT / "token.json"
        if not token_file.exists():
            raise RuntimeError("No YouTube login found. Run: python get_token.py")
        info = json.loads(token_file.read_text(encoding="utf-8"))

    creds = Credentials.from_authorized_user_info(info)
    if not creds.valid:
        creds.refresh(Request())
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def read_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return default


def write_json(path, data):
    Path(path).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
