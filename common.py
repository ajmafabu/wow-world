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
import time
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

# 3 Tamil Shorts a day: (series, publish time in India time)
# (the old English series - cost, richnormal, dollar, strange - are still in the code
#  but are not in this list, so they are not made any more)
SLOTS = [
    ("facts", "08:00"),    # Amazing facts (அதிசய தகவல்)
    ("whatif", "13:00"),   # What if...? (என்ன நடக்கும்?)
    ("mystery", "20:00"),  # Mystery & Unsolved
]

SCRIPT_LANGUAGE = "Tamil"

CATEGORY_LABEL = {
    "facts": "Amazing Facts (அதிசய தகவல்)",
    "cost": "How Much Does It Cost?",
    "richnormal": "Rich vs Normal",
    "dollar": "What $1 Buys",
    "strange": "Strangest in the World",
    "whatif": "What If...? (என்ன நடக்கும்?)",
    "viral": "Viral Story (இன்றைய வைரல்)",
    "mystery": "Mystery (மர்மம்)",
}

# Which news feeds each series may use (None = Gemini's own well-known topics)
SERIES_FEEDS = {
    "facts": "facts",
    "cost": "luxury",
    "richnormal": None,
    "dollar": None,
    "strange": "facts",
    "whatif": None,
    "viral": "viral",
    "mystery": None,
}

VOICE = env("VOICE", "ta-IN-PallaviNeural")   # Tamil female voice (male: ta-IN-ValluvarNeural)
VOICE_RATE = env("VOICE_RATE", "-4%")
CAPTION_FONT = env("CAPTION_FONT", "Noto Sans Tamil")

YOUTUBE_CATEGORY_ID = "24"  # Entertainment

IST = timezone(timedelta(hours=5, minutes=30))


def now_ist():
    return datetime.now(IST)


def now_utc():
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Gemini
# ---------------------------------------------------------------------------
# Google retires old models often, so we ask Google which models exist
# and use the newest "flash" models automatically.
# (You can still force a list with the GEMINI_MODELS setting.)
_MODEL_CACHE = []
SKIP_MODEL_WORDS = ("image", "tts", "audio", "live", "embedding", "vision", "thinking",
                    "exp", "learnlm", "robotics", "computer", "native")


def _version_key(name):
    numbers = re.findall(r"\d+(?:\.\d+)?", name)
    version = float(numbers[0]) if numbers else 0.0
    is_lite = "lite" in name
    is_preview = "preview" in name
    # newest first, then full flash before lite, then stable before preview
    return (-version, is_lite, is_preview, name)


def gemini_models():
    forced = env("GEMINI_MODELS")
    if forced:
        return [m.strip() for m in forced.split(",") if m.strip()]
    if _MODEL_CACHE:
        return _MODEL_CACHE
    key = env("GEMINI_API_KEY", required=True)
    found = []
    page_token = None
    for _ in range(5):
        params = {"pageSize": 200}
        if page_token:
            params["pageToken"] = page_token
        r = requests.get("https://generativelanguage.googleapis.com/v1beta/models",
                         headers={"x-goog-api-key": key}, params=params, timeout=60)
        if r.status_code != 200:
            raise RuntimeError(f"Could not list Gemini models: HTTP {r.status_code} {r.text[:200]}")
        data = r.json()
        for m in data.get("models", []):
            name = m.get("name", "").replace("models/", "")
            if ("flash" in name and "generateContent" in m.get("supportedGenerationMethods", [])
                    and not any(w in name for w in SKIP_MODEL_WORDS)):
                found.append(name)
        page_token = data.get("nextPageToken")
        if not page_token:
            break
    if not found:
        raise RuntimeError("Google returned no usable Gemini flash models for this key.")
    found = sorted(set(found), key=_version_key)[:4]
    print(f"gemini: using models {found}")
    _MODEL_CACHE.extend(found)
    return _MODEL_CACHE


def gemini_models_by_word(word):
    """Names of Gemini models that have `word` in their name (e.g. 'tts')."""
    key = env("GEMINI_API_KEY", required=True)
    found, page_token = [], None
    for _ in range(5):
        params = {"pageSize": 100}
        if page_token:
            params["pageToken"] = page_token
        r = requests.get("https://generativelanguage.googleapis.com/v1beta/models",
                         headers={"x-goog-api-key": key}, params=params, timeout=30)
        r.raise_for_status()
        data = r.json()
        found += [m["name"].replace("models/", "") for m in data.get("models", [])
                  if word in m.get("name", "")]
        page_token = data.get("nextPageToken")
        if not page_token:
            break
    return sorted(set(found), key=_version_key)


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


BUSY_CODES = (429, 500, 502, 503, 504)  # Google is busy / overloaded -> wait and try again
BUSY_WAITS = [20, 60]                    # seconds before try 2 and try 3 of the same model


def gemini(prompt, want_json=True, temperature=0.9):
    """Ask Gemini. Tries each model in turn until one works.
    If Google says it is busy (503/429...), waits and tries the same model again
    (3 tries per model). 180 second timeout per request."""
    key = env("GEMINI_API_KEY", required=True)
    models = gemini_models()
    last_error = None
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": temperature},
    }
    if want_json:
        body["generationConfig"]["responseMimeType"] = "application/json"

    for model in models:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        for attempt in range(len(BUSY_WAITS) + 1):
            busy = False
            try:
                r = requests.post(url, headers={"x-goog-api-key": key}, json=body, timeout=180)
            except requests.RequestException as e:
                last_error = f"{model}: {type(e).__name__}"
                busy = True
            else:
                if r.status_code == 200:
                    try:
                        parts = r.json()["candidates"][0]["content"]["parts"]
                        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
                    except (KeyError, IndexError, ValueError):
                        last_error = f"{model}: empty answer"
                        break  # try the next model
                    if not want_json:
                        return text
                    try:
                        return parse_json(text)
                    except ValueError:
                        last_error = f"{model}: answer was not valid JSON"
                        break  # try the next model
                last_error = f"{model}: HTTP {r.status_code} {r.text[:200]}"
                busy = r.status_code in BUSY_CODES
            if not busy:
                break  # a real error (e.g. 404) -> next model
            if attempt < len(BUSY_WAITS):
                wait = BUSY_WAITS[attempt]
                print(f"gemini: {model} busy, waiting {wait} s (try {attempt + 1})")
                time.sleep(wait)
    # Gemini failed everywhere -> use the free Cloudflare backup writer
    print(f"gemini: all models failed ({last_error}). Trying the Cloudflare backup writer.")
    try:
        return cloudflare_text(prompt, want_json, temperature)
    except Exception as e:
        raise RuntimeError(
            f"All Gemini models failed. Last error: {last_error}. "
            f"Cloudflare backup also failed: {e}")


CF_TEXT_MODELS = ["@cf/meta/llama-3.3-70b-instruct-fp8-fast", "@cf/meta/llama-3.1-70b-instruct"]


def cloudflare_text(prompt, want_json=True, temperature=0.9):
    """Backup writer: a free Cloudflare Workers AI text model (same keys as the pictures)."""
    account = env("CF_ACCOUNT_ID")
    token = env("CF_AI_TOKEN")
    if not account or not token:
        raise RuntimeError("CF_ACCOUNT_ID or CF_AI_TOKEN secret is missing")
    if want_json:
        prompt += "\n\nReply with ONLY the JSON. No extra words, no ``` fences."
    last_error = None
    for model in CF_TEXT_MODELS:
        for attempt in range(2):
            try:
                r = requests.post(
                    f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{model}",
                    headers={"Authorization": f"Bearer {token}"},
                    json={"messages": [{"role": "user", "content": prompt}],
                          "max_tokens": 3000, "temperature": min(temperature, 1.0)},
                    timeout=180)
            except requests.RequestException as e:
                last_error = f"{model}: {type(e).__name__}"
                time.sleep(10)
                continue
            if r.status_code != 200:
                last_error = f"{model}: HTTP {r.status_code} {r.text[:150]}"
                if r.status_code in BUSY_CODES:
                    time.sleep(15)
                    continue
                break  # real error -> next model
            try:
                out = r.json()["result"]["response"]
            except (KeyError, ValueError, TypeError):
                last_error = f"{model}: empty answer"
                continue
            if isinstance(out, (dict, list)):
                return out if want_json else json.dumps(out)
            if not want_json:
                return out
            try:
                print(f"cloudflare backup writer worked ({model})")
                return parse_json(out)
            except ValueError:
                last_error = f"{model}: answer was not valid JSON"
    raise RuntimeError(last_error or "unknown error")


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
